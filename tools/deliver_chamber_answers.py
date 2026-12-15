"""Seam 3 Public Delivery Loop: answers.jsonl + D15 -> queued-s3 Issue Verdict Receipt.

Stdlib-only, zero AWS secrets required: reads public HTTPS S3 tails (answers.jsonl,
d15/broadcasts.jsonl), matches records against open GitHub Issues labeled `queued-s3`
and lacking `answered`, posts sanitized Chamber Verdict Receipts, and swaps labels.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ANSWERS_URL = "https://elpida-external-interfaces.s3.eu-north-1.amazonaws.com/guest_chamber/answers.jsonl"
D15_BROADCASTS_URL = "https://elpida-external-interfaces.s3.eu-north-1.amazonaws.com/d15/broadcasts.jsonl"
VERDICT_MARKER = "[ELPIDA-CHAMBER-VERDICT v1]"

_CONTROL_OR_BIDI_RE = re.compile(
    r"(?:<!--|-->|<\s*/?(?:script|iframe|tool|tool_call|tool_calls|tool_use|search_query|function_call|function_calls|invoke)\b[^>]*>"
    r"|<div\b[^>]*\bclass\s*=\s*(?:[\"'][^\"']*\btool-call\b[^\"']*[\"']|tool-call\b)[^>]*>"
    r"|[\u202a-\u202e\u2066-\u2069\u200e\u200f\U000e0000-\U000e007f])",
    re.IGNORECASE,
)


def sanitize_public_text(text: Any, *, max_len: int = 2400) -> str:
    """Strip control XML, HTML comments, BiDi overrides, and Unicode tags from S3 prose."""
    norm = unicodedata.normalize("NFKC", "" if text is None else str(text))
    cleaned = _CONTROL_OR_BIDI_RE.sub(" [redacted] ", norm).strip()
    return cleaned[:max_len]


def _default_fetch_text(url: str, tail_bytes: int = 262144) -> str:  # pragma: no cover
    headers = {"User-Agent": "elpida-guest-chamber-deliver/1.0"}
    if tail_bytes > 0:
        headers["Range"] = f"bytes=-{int(tail_bytes)}"
    req = Request(url, headers=headers, method="GET")
    with urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_jsonl_records(raw: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for line in str(raw or "").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


class GitHubIssuesAdapter(Protocol):
    def list_open_queued_issues(self) -> List[Dict[str, Any]]: ...
    def list_issue_comments(self, issue_number: int) -> List[Dict[str, Any]]: ...
    def create_comment(self, issue_number: int, body: str) -> None: ...
    def add_labels(self, issue_number: int, labels: Sequence[str]) -> None: ...
    def remove_label(self, issue_number: int, label: str) -> None: ...


class UrllibGitHubIssuesAdapter:  # pragma: no cover
    def __init__(self, repo: str, token: str) -> None:
        self.repo = repo
        self.token = token

    def _req(self, method: str, path: str, body: Optional[Any] = None, allow_404: bool = False) -> Any:
        req = Request(
            f"https://api.github.com{path}",
            data=None if body is None else json.dumps(body).encode("utf-8"),
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "elpida-guest-chamber-deliver/1.0",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except HTTPError as exc:
            if allow_404 and exc.code == 404:
                return {}
            raise

    def list_open_queued_issues(self) -> List[Dict[str, Any]]:
        rows = self._req("GET", f"/repos/{self.repo}/issues?state=open&labels=queued-s3&per_page=100")
        return [r for r in (rows or []) if isinstance(r, dict) and "pull_request" not in r]

    def list_issue_comments(self, issue_number: int) -> List[Dict[str, Any]]:
        comments: List[Dict[str, Any]] = []
        for page in range(1, 11):
            chunk = list(self._req("GET", f"/repos/{self.repo}/issues/{int(issue_number)}/comments?per_page=100&page={page}"))
            comments.extend(chunk)
            if len(chunk) < 100:
                break
        return comments

    def create_comment(self, issue_number: int, body: str) -> None:
        self._req("POST", f"/repos/{self.repo}/issues/{int(issue_number)}/comments", {"body": body})

    def add_labels(self, issue_number: int, labels: Sequence[str]) -> None:
        self._req("POST", f"/repos/{self.repo}/issues/{int(issue_number)}/labels", {"labels": list(labels)})

    def remove_label(self, issue_number: int, label: str) -> None:
        from urllib.parse import quote
        self._req("DELETE", f"/repos/{self.repo}/issues/{int(issue_number)}/labels/{quote(label, safe='')}", allow_404=True)


def _match_issue_number(answer: Dict[str, Any]) -> Optional[int]:
    raw_num = answer.get("issue_number")
    if isinstance(raw_num, int) and not isinstance(raw_num, bool):
        return raw_num
    qid = str(answer.get("question_id") or "")
    m = re.match(r"^(?:gh-issue-|gh-)(\d+)\b", qid)
    if m:
        return int(m.group(1))
    return None


def _tally_seat_ballots(seat_ballots: Any) -> Optional[Tuple[int, int, int]]:
    if not isinstance(seat_ballots, list) or not seat_ballots:
        return None
    d_for, d_against, d_abstain = 0, 0, 0
    seen = 0
    for ballot in seat_ballots:
        if not isinstance(ballot, dict):
            continue
        seen += 1
        b_st = str(ballot.get("stance") or ballot.get("vote") or "").upper()
        if b_st in ("APPROVE", "LEAN_APPROVE"):
            d_for += 1
        elif b_st in ("REJECT", "LEAN_REJECT", "VETO"):
            d_against += 1
        else:
            d_abstain += 1
    return (d_for, d_against, d_abstain) if seen else None


def _compute_hollow_gap(answer: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    for_cnt = answer.get("headcount_for")
    against_cnt = answer.get("headcount_against")
    abstain_cnt = answer.get("abstain_count")
    if for_cnt is None:
        tallied = _tally_seat_ballots(answer.get("seat_ballots"))
        if tallied is not None:
            for_cnt, against_cnt, abstain_cnt = tallied
    mass = answer.get("conviction_mass")
    if mass is None and answer.get("approval_rate") is not None:
        raw_val = answer["approval_rate"]
        is_int_pct = isinstance(raw_val, int) and not isinstance(raw_val, bool)
        raw_rate = float(raw_val)
        mass = (raw_rate / 100.0) if (is_int_pct or abs(raw_rate) > 1.0) else raw_rate
    if answer.get("hollow_unanimity_gap") is not None:
        return (
            float(for_cnt) / max(1, int(for_cnt or 0) + int(against_cnt or 0) + int(abstain_cnt or 0)) if for_cnt is not None else None,
            float(mass) if mass is not None else None,
            float(answer["hollow_unanimity_gap"]),
        )
    if for_cnt is not None and mass is not None:
        total = max(1, int(for_cnt) + int(against_cnt or 0) + int(abstain_cnt or 0))
        headcount_ratio = float(for_cnt) / float(total)
        return headcount_ratio, float(mass), round(float(mass) - headcount_ratio, 4)
    return None, (float(mass) if mass is not None else None), None


def _safe_token(val: Any, max_len: int = 48) -> str:
    return sanitize_public_text(val, max_len=max_len).replace("`", "'").replace("\n", " ").replace("\r", " ")


def format_verdict_receipt(
    *,
    issue_number: int,
    answer: Dict[str, Any],
    d15_record: Optional[Dict[str, Any]] = None,
) -> str:
    """Format sanitized Chamber Verdict Receipt citing 10-seat scores, gap, and D15 permalink."""
    qid = _safe_token(answer.get("question_id") or "", max_len=120)
    aid = _safe_token(answer.get("id") or answer.get("answer_id") or "", max_len=120)
    canonical_sha = _safe_token(answer.get("canonical_sha256") or "", max_len=128)
    cycle = _safe_token(answer.get("body_cycle") if answer.get("body_cycle") is not None else answer.get("cycle"), max_len=32)
    answered_at = _safe_token(answer.get("answered_at_utc") or answer.get("timestamp") or "", max_len=64)
    verdict = _safe_token(answer.get("verdict") or "RECORDED", max_len=48)
    _, mass, gap = _compute_hollow_gap(answer)

    lines = [
        VERDICT_MARKER,
        f"**Chamber Verdict Receipt — Issue #{int(issue_number)}** (`AUTHORIZES_NOTHING: true`)",
        f"- **Question ID:** `{qid}` | **Answer ID:** `{aid}`",
        f"- **BODY Cycle:** `{cycle}` | **Answered UTC:** `{answered_at}` | **Verdict:** `{verdict}`",
    ]
    if canonical_sha:
        lines.append(f"- **Canonical SHA-256:** `{canonical_sha}`")
    seat_ballots = answer.get("seat_ballots") or []
    hc_for = answer.get("headcount_for")
    hc_against = answer.get("headcount_against")
    hc_abstain = answer.get("abstain_count")
    if hc_for is None:
        tallied = _tally_seat_ballots(seat_ballots)
        if tallied is not None:
            hc_for, hc_against, hc_abstain = tallied
    if hc_for is not None or mass is not None:
        lines.append(
            f"- **Vote Fidelity:** for=`{_safe_token(hc_for, 16)}` "
            f"against=`{_safe_token(hc_against, 16)}` "
            f"abstain=`{_safe_token(hc_abstain, 16)}` | conviction_mass=`{mass}` | hollow_unanimity_gap=`{gap}`"
        )

    if isinstance(seat_ballots, list) and seat_ballots:
        lines.append("- **10-Seat Ballots (`seat_axiom` -> `invoked_axiom`):**")
        for ballot in seat_ballots[:12]:
            if not isinstance(ballot, dict):
                continue
            seat = _safe_token(ballot.get("seat") or "?", max_len=32)
            s_ax = _safe_token(ballot.get("seat_axiom") or "?", max_len=16)
            i_ax = _safe_token(ballot.get("invoked_axiom") or s_ax, max_len=16)
            stance = _safe_token(ballot.get("stance") or ballot.get("vote") or "?", max_len=32)
            raw_score = ballot.get("score") if ballot.get("score") is not None else ballot.get("weight")
            score = _safe_token(raw_score, max_len=16)
            ax_label = s_ax if i_ax == s_ax else f"{s_ax} invoked {i_ax}"
            lines.append(f"  - `{seat} [{ax_label}]`: `{stance}` (score=`{score}`)")

    d15_id = _safe_token(
        answer.get("d15_broadcast_id") or (d15_record or {}).get("broadcast_id") or "",
        max_len=64,
    )
    if d15_id:
        lines.append(f"- **Linked D15 Broadcast:** `{d15_id}` (`{D15_BROADCASTS_URL}`)")

    prose = sanitize_public_text(answer.get("answer") or "", max_len=1600)
    if prose:
        quoted = "\n".join(f"> {line}" for line in prose.splitlines())
        lines.extend(["", "**Parliamentary Synthesis (untrusted public S3 prose, quoted):**", quoted])

    return "\n".join(lines)


def deliver_pending_answers(
    *,
    gh: GitHubIssuesAdapter,
    fetch_text=_default_fetch_text,
) -> List[Dict[str, Any]]:
    """Match S3 answers.jsonl & D15 broadcasts to open `queued-s3` issues lacking `answered`."""
    try:
        answers_raw = fetch_text(ANSWERS_URL, 262144)
    except HTTPError as exc:
        if exc.code in (403, 404, 416):
            answers_raw = ""
        else:
            raise
    answers = parse_jsonl_records(answers_raw)
    d15_rows = parse_jsonl_records(fetch_text(D15_BROADCASTS_URL, 131072))
    d15_by_id = {str(r.get("broadcast_id")): r for r in d15_rows if r.get("broadcast_id")}

    latest_answer_by_issue: Dict[int, Dict[str, Any]] = {}
    for ans in answers:
        inum = _match_issue_number(ans)
        if inum is not None:
            latest_answer_by_issue[inum] = ans

    delivered: List[Dict[str, Any]] = []
    for issue in gh.list_open_queued_issues():
        inum = int(issue["number"])
        label_names = {str(lbl.get("name", "")) for lbl in (issue.get("labels") or [])}
        if "answered" in label_names:
            continue
        ans = latest_answer_by_issue.get(inum)
        if ans is None:
            continue

        comments = gh.list_issue_comments(inum)
        qid = str(ans.get("question_id") or "")
        already_posted = any(
            VERDICT_MARKER in str(c.get("body") or "") and (not qid or qid in str(c.get("body") or ""))
            for c in comments
        )
        if already_posted:
            gh.add_labels(inum, ["answered"])
            gh.remove_label(inum, "queued-s3")
            continue

        d15_rec = d15_by_id.get(str(ans.get("d15_broadcast_id") or ""))
        body = format_verdict_receipt(issue_number=inum, answer=ans, d15_record=d15_rec)
        gh.create_comment(inum, body)
        gh.add_labels(inum, ["answered"])
        gh.remove_label(inum, "queued-s3")
        delivered.append({"issue_number": inum, "question_id": qid, "answer_id": ans.get("id")})

    return delivered


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover
    parser = argparse.ArgumentParser(description="Deliver S3 Guest Chamber verdicts to queued GitHub Issues")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "XOF-ops/XOF-ops-elpida-guest-chamber"))
    args = parser.parse_args(argv)
    token = os.environ["GITHUB_TOKEN"]
    gh = UrllibGitHubIssuesAdapter(repo=args.repo, token=token)
    delivered = deliver_pending_answers(gh=gh)
    print(json.dumps({"delivered_count": len(delivered), "delivered": delivered}, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
