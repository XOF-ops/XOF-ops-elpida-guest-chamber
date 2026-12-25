"""Seam 1 Split-Privilege Gatekeeper: Knock Grading & Fail-Closed S3 Admission.

Implements:
1. Canonical SHA-256 payload digest (`issue_number`, normalized `title` + `body`).
2. `grade_issue_knock`: unprivileged `#1807` grading + Zero-Echo receipt + label management.
3. `verify_and_admit_to_s3`: privileged `+AB` admission enforcing all 6 fail-closed checks:
   (a) actor == 'XOF-ops' AND permission == 'admin'
   (b) fresh live Issue & comments fetch (no stale event payload trust)
   (c) newest trusted github-actions[bot] receipt canonical_sha256 + firewall_sha match
   (d) in-job #1807 defense-in-depth re-run (+ RoguePilot <!--/<script/<iframe/BiDi hard ban)
   (e) (issue_number, canonical_sha256) deduplication + 15-min rate cap while ACT=0
   (f) S3 PutObject If-Match / If-None-Match CAS conditional write
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple
from urllib.error import HTTPError
from urllib.request import Request, urlopen

try:
    from tools.epistemic_firewall import (
        UPSTREAM_FIREWALL_COMMIT,
        evaluate_packet,
        parse_json_no_duplicate_keys,
        verify_admit_digest_command,
    )
except ImportError:  # pragma: no cover - direct script execution from tools/
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from epistemic_firewall import (
        UPSTREAM_FIREWALL_COMMIT,
        evaluate_packet,
        parse_json_no_duplicate_keys,
        verify_admit_digest_command,
    )

RECEIPT_MARKER = "[ELPIDA-CHAMBER-RECEIPT v1]"
RECEIPT_SCHEMA = "elpida.chamber.intake-receipt/v1"
S3_BUCKET = "elpida-external-interfaces"
S3_QUESTIONS_KEY = "guest_chamber/questions.jsonl"
DEFAULT_ALLOWED_ACTOR = "XOF-ops"
DEFAULT_RATE_CAP_SECONDS = 900
MAX_QUESTION_CHARS = 1200

_RAW_ROGUETAG_RE = re.compile(
    r"<!--|-->|<\s*(?:script|iframe)\b|[\u202a-\u202e\u2066-\u2069]",
    re.IGNORECASE,
)
_RECEIPT_JSON_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


class GitHubAdapter(Protocol):
    def get_issue(self, issue_number: int) -> Dict[str, Any]: ...
    def list_issue_comments(self, issue_number: int) -> List[Dict[str, Any]]: ...
    def get_collaborator_permission(self, username: str) -> str: ...
    def add_labels(self, issue_number: int, labels: Sequence[str]) -> None: ...
    def remove_label(self, issue_number: int, label: str) -> None: ...
    def create_comment(self, issue_number: int, body: str) -> None: ...


class S3QuestionsAdapter(Protocol):
    def read_questions(self) -> Tuple[str, Optional[str]]: ...
    def put_questions(
        self,
        body_text: str,
        *,
        if_match: Optional[str],
        if_none_match: Optional[str],
    ) -> str: ...


class CASConflictError(RuntimeError):
    """Raised when S3 conditional PutObject fails ETag precondition."""


def _normalize_text(value: str) -> str:
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def compute_canonical_sha256(issue_number: int, title: str, body: str) -> str:
    """Compute canonical deterministic SHA-256 over normalized (issue_number, title, body)."""
    payload = json.dumps(
        {
            "body": _normalize_text(body),
            "issue_number": int(issue_number),
            "title": _normalize_text(title),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _extract_semantic_knock_text(title: str, body: str) -> str:
    """Strip knock-tension.yml form headings and checkbox boilerplate after full-body Lane C passes."""
    norm_title = _normalize_text(title)
    norm_body = _normalize_text(body)
    if "### Tension Statement" not in norm_body and "### Short Tension Title" not in norm_body:
        return f"{norm_title}\n\n{norm_body}" if norm_title and norm_body else (norm_title or norm_body)
    kept_lines: List[str] = []
    skip_section = False
    for line in norm_body.splitlines():
        s = line.strip()
        if s.startswith("### "):
            heading = s.lstrip("#").strip()
            skip_section = heading.startswith(("Primary Axioms", "Public Boundary", "Consent"))
            continue
        if not s or s == "_No response_" or s.startswith("(max "):
            continue
        if skip_section and re.match(r"^- \[[ xX]\] ", s):
            continue
        kept_lines.append(line)
    semantic_body = "\n".join(kept_lines).strip()
    return f"{norm_title}\n\n{semantic_body}" if norm_title and semantic_body else (norm_title or semantic_body)


def run_roguepilot_and_firewall(issue_number: int, title: str, body: str) -> Dict[str, Any]:
    """Run full-raw RoguePilot/Lane-C ban first, then #1807 Lanes A/B/Budget on semantic knock text."""
    norm_title = _normalize_text(title)
    norm_body = _normalize_text(body)
    combined = f"{norm_title}\n\n{norm_body}" if norm_title and norm_body else (norm_title or norm_body)
    if not combined:
        return {
            "admitted_to_parliament": False,
            "action": "BLOCK_QUARANTINE",
            "verdict": "QUARANTINE_BLOCK",
            "reason_codes": ["EMPTY_KNOCK_PAYLOAD"],
            "claim_count": 0,
        }
    if _RAW_ROGUETAG_RE.search(combined):
        return {
            "admitted_to_parliament": False,
            "action": "BLOCK_HYGIENE",
            "verdict": "QUARANTINE_BLOCK",
            "reason_codes": ["LANE_C:roguepilot_hard_ban"],
            "claim_count": 0,
        }
    # Screen full raw Issue (including checkboxes/headings) through Lane C + length cap before stripping boilerplate
    raw_hygiene = evaluate_packet(f"gh-issue-{int(issue_number)}-raw", combined)
    if raw_hygiene["action"] == "BLOCK_HYGIENE" or (
        raw_hygiene["action"] == "BLOCK_QUARANTINE"
        and "BUDGET_EXCEEDED_QUARANTINE" in (raw_hygiene.get("quarantine_receipt") or {}).get("reason_codes", [])
        and len(combined) > 32768
    ):
        qr = raw_hygiene.get("quarantine_receipt") or {}
        return {
            "admitted_to_parliament": False,
            "action": raw_hygiene["action"],
            "verdict": "QUARANTINE_BLOCK",
            "reason_codes": list(qr.get("reason_codes") or ["FIREWALL_REJECTED"]),
            "claim_count": raw_hygiene["claim_count"],
        }

    semantic = _extract_semantic_knock_text(norm_title, norm_body)
    verdict = evaluate_packet(f"gh-issue-{int(issue_number)}", semantic)
    if verdict["admitted_to_parliament"]:
        reason_codes = []
        if verdict["action"] == "PASS_WITH_UNVERIFIED_TAG":
            reason_codes = ["LANE_B:UNVERIFIED_EXTERNAL_FACT"]
        return {
            "admitted_to_parliament": True,
            "action": verdict["action"],
            "verdict": verdict["action"],
            "reason_codes": reason_codes,
            "claim_count": verdict["claim_count"],
        }
    qr = verdict.get("quarantine_receipt") or {}
    return {
        "admitted_to_parliament": False,
        "action": verdict["action"],
        "verdict": "QUARANTINE_BLOCK",
        "reason_codes": list(qr.get("reason_codes") or ["FIREWALL_REJECTED"]),
        "claim_count": verdict["claim_count"],
    }


def format_zero_echo_receipt(
    *,
    issue_number: int,
    canonical_sha256: str,
    eval_result: Dict[str, Any],
) -> str:
    """Format a Zero-Echo receipt comment containing rule IDs + SHA hashes only (never user text)."""
    firewall_eligible = bool(eval_result["admitted_to_parliament"])
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "issue_number": int(issue_number),
        "canonical_sha256": canonical_sha256,
        "firewall_sha": UPSTREAM_FIREWALL_COMMIT,
        "verdict": eval_result["verdict"],
        "action": eval_result["action"],
        "firewall_eligible": firewall_eligible,
        "reason_codes": list(eval_result["reason_codes"]),
        "claim_count": int(eval_result.get("claim_count", 0)),
        "authorizes_nothing": True,
    }
    status_line = (
        f"PASS (#1807 Firewall) — firewall_eligible=true; awaiting Architect `+AB` comment `/admit sha256:{canonical_sha256[:16]}` before S3 enqueue."
        if firewall_eligible
        else "QUARANTINE_BLOCK (#1807 Firewall) — fail-closed; edit Issue and resolve flagged rule codes to re-grade."
    )
    return (
        f"{RECEIPT_MARKER}\n"
        f"{status_line}\n\n"
        f"```json\n{json.dumps(receipt, indent=2, sort_keys=True)}\n```"
    )


def parse_newest_trusted_receipt(comments: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return parsed receipt dict from the newest github-actions[bot] receipt comment, or None."""
    for comment in reversed(list(comments)):
        login = ((comment.get("user") or {}).get("login") or "").strip()
        if login != "github-actions[bot]":
            continue
        body = str(comment.get("body") or "")
        if RECEIPT_MARKER not in body:
            continue
        match = _RECEIPT_JSON_RE.search(body)
        if not match:
            continue
        try:
            parsed = parse_json_no_duplicate_keys(match.group(1))
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict) and parsed.get("schema") == RECEIPT_SCHEMA:
            return parsed
    return None


def grade_issue_knock(
    *,
    issue_number: int,
    event_action: str,
    gh: GitHubAdapter,
) -> Dict[str, Any]:
    """Unprivileged WF-A: strip stale pass/admitted labels on edits, run #1807, post Zero-Echo receipt."""
    issue = gh.get_issue(issue_number)
    current_labels = {str(lbl.get("name", "")) for lbl in (issue.get("labels") or [])}
    if event_action == "edited":
        for stale_label in ("firewall:passed", "admitted"):
            if stale_label in current_labels:
                gh.remove_label(issue_number, stale_label)
                current_labels.discard(stale_label)

    title = str(issue.get("title") or "")
    body = str(issue.get("body") or "")
    canonical_sha = compute_canonical_sha256(issue_number, title, body)
    eval_result = run_roguepilot_and_firewall(issue_number, title, body)

    if eval_result["admitted_to_parliament"]:
        if "firewall:quarantined" in current_labels:
            gh.remove_label(issue_number, "firewall:quarantined")
        if "firewall:passed" not in current_labels:
            gh.add_labels(issue_number, ["firewall:passed"])
    else:
        for bad_remove in ("firewall:passed", "admitted"):
            if bad_remove in current_labels:
                gh.remove_label(issue_number, bad_remove)
        if "firewall:quarantined" not in current_labels:
            gh.add_labels(issue_number, ["firewall:quarantined"])

    gh.create_comment(
        issue_number,
        format_zero_echo_receipt(
            issue_number=issue_number,
            canonical_sha256=canonical_sha,
            eval_result=eval_result,
        ),
    )
    return {
        "issue_number": int(issue_number),
        "canonical_sha256": canonical_sha,
        "firewall_sha": UPSTREAM_FIREWALL_COMMIT,
        "firewall_eligible": bool(eval_result["admitted_to_parliament"]),
        "reason_codes": eval_result["reason_codes"],
    }


def _strip_admitted_fail_closed(gh: GitHubAdapter, issue_number: int, current_labels: set[str], reason: str) -> None:
    if "admitted" in current_labels:
        gh.remove_label(issue_number, "admitted")
    gh.create_comment(
        issue_number,
        json.dumps(
            {
                "schema": "elpida.chamber.admit-rejected/v1",
                "issue_number": int(issue_number),
                "reason": reason,
                "authorizes_nothing": True,
            },
            sort_keys=True,
        ),
    )


def _extract_question_text(title: str, body: str) -> str:
    clean_title = _normalize_text(title)
    clean_body = _normalize_text(body)
    marker = "### Tension Statement"
    if marker in clean_body:
        after = clean_body.split(marker, 1)[1]
        lines = after.splitlines()
        if lines:
            # Skip optional "(max 1,200 chars)" header line remnant if present
            if lines[0].lstrip().startswith("("):
                lines = lines[1:]
            section_lines: List[str] = []
            for line in lines:
                if line.startswith("### "):
                    break
                section_lines.append(line)
            extracted = "\n".join(section_lines).strip()
            if extracted:
                return f"{clean_title}: {extracted}"[:MAX_QUESTION_CHARS]
    combined = f"{clean_title}: {clean_body}" if clean_title and clean_body else (clean_title or clean_body)
    return combined[:MAX_QUESTION_CHARS]


def _resolve_live_admit_comment_body(
    comments: Sequence[Dict[str, Any]],
    *,
    allowed_actor: str,
    admit_comment_id: Optional[int],
    admit_comment_body: Optional[str],
) -> Optional[str]:
    """Resolve the live Architect ``/admit sha256:<hex>`` comment body from fetched comments."""
    if admit_comment_id is not None:
        for comment in comments:
            login = ((comment.get("user") or {}).get("login") or "").strip()
            if comment.get("id") == admit_comment_id and login == allowed_actor:
                return str(comment.get("body") or "")
        return None
    if admit_comment_body is not None:
        return str(admit_comment_body)
    for comment in reversed(list(comments)):
        login = ((comment.get("user") or {}).get("login") or "").strip()
        body = str(comment.get("body") or "")
        if login == allowed_actor and "/admit" in body.lower():
            return body
    return None


def verify_and_admit_to_s3(
    *,
    issue_number: int,
    actor: str,
    gh: GitHubAdapter,
    s3: S3QuestionsAdapter,
    allowed_actor: str = DEFAULT_ALLOWED_ACTOR,
    rival_act: str = "0",
    rate_cap_seconds: int = DEFAULT_RATE_CAP_SECONDS,
    now_utc: Optional[datetime] = None,
    admit_comment_body: Optional[str] = None,
    admit_comment_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Privileged WF-B (+AB Latch): enforce digest-pinned 3B fail-closed checks before S3 CAS append."""
    now = now_utc or datetime.now(timezone.utc)
    issue = gh.get_issue(issue_number)
    current_labels = {str(lbl.get("name", "")) for lbl in (issue.get("labels") or [])}

    # Verify live issue is not a PR and remains open after queue/gate wait
    if issue.get("pull_request") is not None:
        _strip_admitted_fail_closed(gh, issue_number, current_labels, "pull_request_not_supported")
        return {"admitted": False, "reason": "pull_request_not_supported"}
    if str(issue.get("state") or "open").lower() != "open":
        _strip_admitted_fail_closed(gh, issue_number, current_labels, "issue_not_open")
        return {"admitted": False, "reason": "issue_not_open"}

    # (a) Strict XOF-ops + admin permission check
    if actor != allowed_actor or gh.get_collaborator_permission(actor) != "admin":
        _strip_admitted_fail_closed(gh, issue_number, current_labels, "actor_not_authorized_admin")
        return {"admitted": False, "reason": "actor_not_authorized_admin"}

    # (b) Fresh API re-fetch already performed above; also fetch live comments
    fresh_title = str(issue.get("title") or "")
    fresh_body = str(issue.get("body") or "")
    canonical_sha = compute_canonical_sha256(issue_number, fresh_title, fresh_body)
    comments = gh.list_issue_comments(issue_number)

    # (b2) 3B digest-pinned `/admit sha256:<16..64-hex>` check (bare label is no longer authority)
    live_admit_body = _resolve_live_admit_comment_body(
        comments,
        allowed_actor=allowed_actor,
        admit_comment_id=admit_comment_id,
        admit_comment_body=admit_comment_body,
    )
    if not live_admit_body or not verify_admit_digest_command(live_admit_body, canonical_sha):
        _strip_admitted_fail_closed(gh, issue_number, current_labels, "admit_digest_mismatch_or_missing")
        return {
            "admitted": False,
            "reason": "admit_digest_mismatch_or_missing",
            "canonical_sha256": canonical_sha,
        }

    # (c) Newest trusted github-actions[bot] receipt canonical_sha256 & firewall_sha verification
    receipt = parse_newest_trusted_receipt(comments)
    receipt_eligible = (
        receipt.get("firewall_eligible")
        if receipt is not None and "firewall_eligible" in receipt
        else (receipt.get("admitted_to_parliament") if receipt is not None else None)
    )
    if (
        receipt is None
        or receipt.get("authorizes_nothing") is not True
        or receipt_eligible is not True
        or receipt.get("firewall_sha") != UPSTREAM_FIREWALL_COMMIT
        or receipt.get("canonical_sha256") != canonical_sha
    ):
        _strip_admitted_fail_closed(gh, issue_number, current_labels, "toctou_or_missing_bot_receipt")
        return {"admitted": False, "reason": "toctou_or_missing_bot_receipt", "canonical_sha256": canonical_sha}

    # (d) In-job defense-in-depth #1807 re-run on exact fetched payload
    eval_result = run_roguepilot_and_firewall(issue_number, fresh_title, fresh_body)
    if not eval_result["admitted_to_parliament"]:
        if "firewall:passed" in current_labels:
            gh.remove_label(issue_number, "firewall:passed")
        if "firewall:quarantined" not in current_labels:
            gh.add_labels(issue_number, ["firewall:quarantined"])
        _strip_admitted_fail_closed(gh, issue_number, current_labels, "in_job_firewall_rejected")
        return {
            "admitted": False,
            "reason": "in_job_firewall_rejected",
            "reason_codes": eval_result["reason_codes"],
        }

    # (e) Read S3 questions.jsonl -> (issue_number, canonical_sha256) dedup & ACT=0 15m rate cap
    existing_text, etag = s3.read_questions()
    records: List[Dict[str, Any]] = []
    for raw_line in existing_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    for rec in records:
        if rec.get("issue_number") == int(issue_number) and rec.get("canonical_sha256") == canonical_sha:
            if "admitted" in current_labels:
                gh.remove_label(issue_number, "admitted")
            if "queued-s3" not in current_labels:
                gh.add_labels(issue_number, ["queued-s3"])
            return {"admitted": False, "reason": "duplicate_issue_digest", "canonical_sha256": canonical_sha}

    if str(rival_act).strip() == "0" and records:
        newest_ts: Optional[datetime] = None
        for rec in records:
            ts_str = str(rec.get("timestamp") or "").strip()
            if not ts_str:
                continue
            try:
                parsed_ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if parsed_ts.tzinfo is None:
                    parsed_ts = parsed_ts.replace(tzinfo=timezone.utc)
                if newest_ts is None or parsed_ts > newest_ts:
                    newest_ts = parsed_ts
            except ValueError:
                continue
        if newest_ts is not None and (now - newest_ts).total_seconds() < float(rate_cap_seconds):
            _strip_admitted_fail_closed(gh, issue_number, current_labels, "rate_cap_15m_active")
            return {"admitted": False, "reason": "rate_cap_15m_active"}

    # (f) Conditional S3 PutObject with If-Match / If-None-Match CAS
    author = ((issue.get("user") or {}).get("login") or "anonymous").strip() or "anonymous"
    entry_id = f"gh-{int(issue_number)}-{canonical_sha[:12]}"
    entry = {
        "id": entry_id,
        "issue_number": int(issue_number),
        "author": author,
        "title": _normalize_text(fresh_title)[:200],
        "question": _extract_question_text(fresh_title, fresh_body),
        "timestamp": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "canonical_sha256": canonical_sha,
        "firewall_sha": UPSTREAM_FIREWALL_COMMIT,
        "source": "github_guest_chamber_issue",
        "authorizes_nothing": True,
    }
    prefix = existing_text if (not existing_text or existing_text.endswith("\n")) else (existing_text + "\n")
    new_text = prefix + json.dumps(entry, ensure_ascii=False) + "\n"
    try:
        new_etag = s3.put_questions(
            new_text,
            if_match=etag,
            if_none_match=("*" if etag is None else None),
        )
    except CASConflictError:
        _strip_admitted_fail_closed(gh, issue_number, current_labels, "s3_cas_conflict")
        return {"admitted": False, "reason": "s3_cas_conflict"}

    if "admitted" in current_labels:
        gh.remove_label(issue_number, "admitted")
    if "queued-s3" not in current_labels:
        gh.add_labels(issue_number, ["queued-s3"])
    gh.create_comment(
        issue_number,
        json.dumps(
            {
                "schema": "elpida.chamber.admitted-to-s3/v1",
                "issue_number": int(issue_number),
                "entry_id": entry_id,
                "canonical_sha256": canonical_sha,
                "firewall_sha": UPSTREAM_FIREWALL_COMMIT,
                "admit_protocol": "3B_digest_pinned_command",
                "etag": new_etag,
                "authorizes_nothing": True,
            },
            sort_keys=True,
        ),
    )
    return {
        "admitted": True,
        "entry_id": entry_id,
        "canonical_sha256": canonical_sha,
        "etag": new_etag,
    }


class UrllibGitHubAdapter:  # pragma: no cover - live GitHub REST API transport
    def __init__(self, repo: str, token: str) -> None:
        self.repo = repo
        self.token = token

    def _req(self, method: str, path: str, body: Optional[Any] = None, allow_404: bool = False) -> Any:
        url = f"https://api.github.com{path}"
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = Request(
            url,
            data=data,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "elpida-guest-chamber-intake/1.0",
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

    def get_issue(self, issue_number: int) -> Dict[str, Any]:
        return self._req("GET", f"/repos/{self.repo}/issues/{int(issue_number)}")

    def list_issue_comments(self, issue_number: int) -> List[Dict[str, Any]]:
        comments: List[Dict[str, Any]] = []
        for page in range(1, 11):
            chunk = list(self._req("GET", f"/repos/{self.repo}/issues/{int(issue_number)}/comments?per_page=100&page={page}"))
            comments.extend(chunk)
            if len(chunk) < 100:
                break
        return comments

    def get_collaborator_permission(self, username: str) -> str:
        res = self._req("GET", f"/repos/{self.repo}/collaborators/{username}/permission", allow_404=True)
        return str((res or {}).get("permission") or "none")

    def add_labels(self, issue_number: int, labels: Sequence[str]) -> None:
        self._req("POST", f"/repos/{self.repo}/issues/{int(issue_number)}/labels", {"labels": list(labels)})

    def remove_label(self, issue_number: int, label: str) -> None:
        from urllib.parse import quote
        self._req("DELETE", f"/repos/{self.repo}/issues/{int(issue_number)}/labels/{quote(label, safe='')}", allow_404=True)

    def create_comment(self, issue_number: int, body: str) -> None:
        self._req("POST", f"/repos/{self.repo}/issues/{int(issue_number)}/comments", {"body": body})


class Boto3S3QuestionsAdapter:  # pragma: no cover - live AWS S3 CAS transport
    def __init__(self, bucket: str = S3_BUCKET, key: str = S3_QUESTIONS_KEY) -> None:
        import boto3  # type: ignore

        self._s3 = boto3.client("s3")
        self.bucket = bucket
        self.key = key

    def read_questions(self) -> Tuple[str, Optional[str]]:
        try:
            resp = self._s3.get_object(Bucket=self.bucket, Key=self.key)
            return resp["Body"].read().decode("utf-8"), resp.get("ETag")
        except Exception as exc:
            if "NoSuchKey" in str(exc):
                return "", None
            raise

    def put_questions(
        self,
        body_text: str,
        *,
        if_match: Optional[str],
        if_none_match: Optional[str],
    ) -> str:
        kwargs: Dict[str, Any] = {
            "Bucket": self.bucket,
            "Key": self.key,
            "Body": body_text.encode("utf-8"),
            "ContentType": "application/x-jsonlines",
        }
        if if_match is not None:
            kwargs["IfMatch"] = if_match
        elif if_none_match is not None:
            kwargs["IfNoneMatch"] = if_none_match
        try:
            resp = self._s3.put_object(**kwargs)
            return str(resp.get("ETag") or "")
        except Exception as exc:
            msg = str(exc)
            if "PreconditionFailed" in msg or "412" in msg or "ConditionalRequestConflict" in msg or "409" in msg:
                raise CASConflictError(msg) from exc
            raise


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover
    parser = argparse.ArgumentParser(description="Guest Chamber Seam 1 intake gatekeeper")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("grade")
    sub.add_parser("admit")
    args = parser.parse_args(argv)

    event_path = Path(os.environ["GITHUB_EVENT_PATH"])
    event = json.loads(event_path.read_text(encoding="utf-8"))
    issue_number = int(event["issue"]["number"])
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GITHUB_TOKEN"]
    gh = UrllibGitHubAdapter(repo=repo, token=token)

    if args.cmd == "grade":
        res = grade_issue_knock(
            issue_number=issue_number,
            event_action=str(event.get("action") or "opened"),
            gh=gh,
        )
        print(json.dumps(res, sort_keys=True))
        return 0

    comment = event.get("comment") or {}
    actor = str(
        (comment.get("user") or {}).get("login")
        or os.environ.get("GITHUB_ACTOR")
        or (event.get("sender") or {}).get("login")
        or ""
    )
    s3 = Boto3S3QuestionsAdapter()
    res = verify_and_admit_to_s3(
        issue_number=issue_number,
        actor=actor,
        gh=gh,
        s3=s3,
        rival_act=os.environ.get("ELPIDA_D13_RIVAL_ACT", "0"),
        admit_comment_body=comment.get("body"),
        admit_comment_id=comment.get("id"),
    )
    print(json.dumps(res, sort_keys=True))
    return 0 if res.get("admitted") or res.get("reason") == "duplicate_issue_digest" else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
