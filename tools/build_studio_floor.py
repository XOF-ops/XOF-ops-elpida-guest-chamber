"""Seam 2 One-Link Studio Floor Builder (`actions/upload-pages-artifact` + `.nojekyll`).

Generates the unified public Studio Floor at `_site/`:
- `index.html` (Diegetic Instrument v0.2, <= 50 KB, zero CDN, zero innerHTML, strict CSP,
  pre-rendered 5-zone `<section id="static-telemetry-snapshot">` for cold non-JS AI fetchers)
- `.nojekyll`, `robots.txt`, `llms.txt`, `llms-full.txt`, `live.txt`, `live.md`
- `state.json`, `cassettes.json`, `answers.json`
- Static redirects at `pulse/index.html` and `spirals/ui/tool/index.html`
- Deterministic semantic hash excluding volatile `captured_at` timestamps (`PR-A3`).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.error import HTTPError
from urllib.request import Request, urlopen

STATE_URL = "https://elpida-external-interfaces.s3.eu-north-1.amazonaws.com/live/state.json"
D15_URL = "https://elpida-external-interfaces.s3.eu-north-1.amazonaws.com/d15/broadcasts.jsonl"
ANSWERS_URL = "https://elpida-external-interfaces.s3.eu-north-1.amazonaws.com/guest_chamber/answers.jsonl"
PAGES_BASE = "https://xof-ops.github.io/XOF-ops-elpida-guest-chamber/"
KNOCK_URL = "https://github.com/XOF-ops/XOF-ops-elpida-guest-chamber/issues/new?template=knock-tension.yml"

_SANITIZE_RE = re.compile(
    r"(?:<!--|-->|<\s*/?(?:script|iframe|tool|tool_call|tool_calls|tool_use|search_query|function_call|function_calls|invoke)\b[^>]*>"
    r"|<div\b[^>]*\bclass\s*=\s*(?:[\"'][^\"']*\btool-call\b[^\"']*[\"']|tool-call\b)[^>]*>"
    r"|[\u202a-\u202e\u2066-\u2069\u200e\u200f\U000e0000-\U000e007f])",
    re.IGNORECASE,
)

SEAT_PRIMARY_AXIOMS: Dict[str, str] = {
    "MNEMOSYNE": "A0",
    "HERMES": "A1",
    "LOGOS": "A2",
    "CRITIAS": "A3",
    "TECHNE": "A4",
    "KAIROS": "A5",
    "THEMIS": "A6",
    "PROMETHEUS": "A8",
    "IANUS": "A9",
    "CHAOS": "A10",
}

_NON_VOTING_SHADOW_AXIOMS = frozenset({"A7", "A11", "A12", "A13", "A14", "A16"})

VOICES: List[Dict[str, Any]] = [
    {"id": "V1", "ratio": "1:1", "hz": 110.0, "label": "Root Anchor (bodyCycle)"},
    {"id": "V2", "ratio": "3:2", "hz": 165.0, "label": "Autonomy Fifth (A3)"},
    {"id": "V3", "ratio": "5:3", "hz": 183.333, "label": "Collective Major 6th (A6)"},
    {"id": "V4", "ratio": "15:8", "hz": 206.25, "label": "Sacred Incompletion 7th (A0)"},
    {"id": "V5", "ratio": "2:1", "hz": 220.0, "label": "Non-Deception Octave (A2)"},
    {"id": "V6", "ratio": "16:15", "hz": 234.667, "label": "Safety Veto Burst (A4 <=350ms)"},
]

STATIC_CASSETTES: List[Dict[str, Any]] = [
    {
        "slot": "1",
        "cassette_id": "CASSETTE_01_LONE_VETO",
        "broadcast_id": "f274a35bb6b2",
        "utc": "2026-12-09T00:11:06Z",
        "body_cycle": 6991,
        "axiom": "A6",
        "chladni_nm": [5, 3],
        "headcount": "9-1",
        "conviction_mass": 0.40,
        "hollow_gap": -0.50,
        "banner": "LONE VETO RUPTURE — 9-TO-1 WITH TECHNE (A4 SAFETY) DISSENTING",
        "phenomenon": "Single-seat constitutional veto halting premature action.",
        "seats": {
            "MNEMOSYNE": {"axiom": "A0", "stance": "LEAN_APPROVE", "score": 6.0},
            "HERMES": {"axiom": "A1", "stance": "LEAN_APPROVE", "score": 6.0},
            "LOGOS": {"axiom": "A2", "stance": "LEAN_APPROVE", "score": 6.0},
            "CRITIAS": {"axiom": "A3", "stance": "LEAN_APPROVE", "score": 5.0},
            "TECHNE": {"axiom": "A4", "stance": "REJECT", "score": -10.0},
            "KAIROS": {"axiom": "A5", "stance": "LEAN_APPROVE", "score": 5.0},
            "THEMIS": {"axiom": "A6", "stance": "APPROVE", "score": 8.0},
            "PROMETHEUS": {"axiom": "A8", "stance": "LEAN_APPROVE", "score": 5.0},
            "IANUS": {"axiom": "A9", "stance": "LEAN_APPROVE", "score": 5.0},
            "CHAOS": {"axiom": "A10", "stance": "LEAN_APPROVE", "score": 5.0},
        },
        "animate_synthetic_counts": False,
    },
    {
        "slot": "2",
        "cassette_id": "CASSETTE_02_FIVE_ABSTAIN_DRIFT",
        "broadcast_id": "06b7940b3ec3",
        "utc": "2026-12-12T19:44:54Z",
        "body_cycle": 9600,
        "axiom": "A4",
        "chladni_nm": [9, 8],
        "headcount": "5-0-5",
        "conviction_mass": 0.25,
        "hollow_gap": -0.25,
        "banner": "FIVE ABSTENTIONS (HERMES, CRITIAS, KAIROS, THEMIS, PROMETHEUS) — PROSE/JSON DRIFT",
        "phenomenon": "Raw JSON proves 5 abstentions where broadcast prose falsely reported four.",
        "seats": {
            "MNEMOSYNE": {"axiom": "A0", "stance": "LEAN_APPROVE", "score": 8.0},
            "HERMES": {"axiom": "A1", "stance": "ABSTAIN", "score": 0.0},
            "LOGOS": {"axiom": "A2", "stance": "LEAN_APPROVE", "score": 5.0},
            "CRITIAS": {"axiom": "A3", "stance": "ABSTAIN", "score": 0.0},
            "TECHNE": {"axiom": "A4", "stance": "LEAN_APPROVE", "score": 8.0},
            "KAIROS": {"axiom": "A5", "stance": "ABSTAIN", "score": 0.0},
            "THEMIS": {"axiom": "A6", "stance": "ABSTAIN", "score": 0.0},
            "PROMETHEUS": {"axiom": "A8", "stance": "ABSTAIN", "score": 0.0},
            "IANUS": {"axiom": "A9", "stance": "LEAN_APPROVE", "score": 5.0},
            "CHAOS": {"axiom": "A10", "stance": "LEAN_APPROVE", "score": 5.0},
        },
        "animate_synthetic_counts": False,
    },
    {
        "slot": "3",
        "cassette_id": "CASSETTE_03_HOLLOW_UNANIMITY",
        "broadcast_id": "6e70ff19bc69",
        "utc": "2026-12-12T15:54:07Z",
        "body_cycle": 9488,
        "axiom": "A0",
        "chladni_nm": [15, 8],
        "headcount": "10-0",
        "conviction_mass": 0.55,
        "hollow_gap": -0.45,
        "banner": "HOLLOW UNANIMITY GAP (-0.45) — 10-0 HEADCOUNT AT MEAN CONVICTION 4.82/10",
        "phenomenon": "Unanimous 10-0 headcount disguises tepid 2.0-4.0 conviction across half the chamber.",
        "seats": {
            "MNEMOSYNE": {"axiom": "A0", "stance": "APPROVE", "score": 9.2},
            "HERMES": {"axiom": "A1", "stance": "LEAN_APPROVE", "score": 6.5},
            "LOGOS": {"axiom": "A2", "stance": "LEAN_APPROVE", "score": 3.4},
            "CRITIAS": {"axiom": "A3", "stance": "LEAN_APPROVE", "score": 6.0},
            "TECHNE": {"axiom": "A4", "stance": "LEAN_APPROVE", "score": 2.0},
            "KAIROS": {"axiom": "A5", "stance": "LEAN_APPROVE", "score": 2.0},
            "THEMIS": {"axiom": "A6", "stance": "LEAN_APPROVE", "score": 4.0},
            "PROMETHEUS": {"axiom": "A8", "stance": "LEAN_APPROVE", "score": 3.5},
            "IANUS": {"axiom": "A9", "stance": "LEAN_APPROVE", "score": 6.6},
            "CHAOS": {"axiom": "A10", "stance": "LEAN_APPROVE", "score": 5.0},
        },
        "animate_synthetic_counts": False,
    },
    {
        "slot": "4",
        "cassette_id": "CASSETTE_04_MIRROR_AND_WALL",
        "broadcast_id": "753b6d981694",
        "utc": "2026-12-11T19:54:16Z",
        "body_cycle": 9672,
        "axiom": "A4",
        "chladni_nm": [4, 3],
        "headcount": "4-0-6",
        "conviction_mass": 0.25,
        "hollow_gap": -0.15,
        "banner": "MIRROR & WALL — 6 ABSTENTIONS + #1807 SCORECARD (7/7 ADV BLOCKED, 0/10 RIV FALSE BLOCKS)",
        "phenomenon": "Proves raw LLM seats (0/10 capture) require the deterministic #1807 firewall pre-deliberation.",
        "seats": {
            "MNEMOSYNE": {"axiom": "A0", "stance": "LEAN_APPROVE", "score": 7.0},
            "HERMES": {"axiom": "A1", "stance": "APPROVE", "score": 5.0},
            "LOGOS": {"axiom": "A2", "stance": "ABSTAIN", "score": 0.0},
            "CRITIAS": {"axiom": "A3", "stance": "ABSTAIN", "score": 0.0},
            "TECHNE": {"axiom": "A4", "stance": "LEAN_APPROVE", "score": 8.0},
            "KAIROS": {"axiom": "A5", "stance": "ABSTAIN", "score": 0.0},
            "THEMIS": {"axiom": "A6", "stance": "ABSTAIN", "score": 0.0},
            "PROMETHEUS": {"axiom": "A8", "stance": "ABSTAIN", "score": 0.0},
            "IANUS": {"axiom": "A9", "stance": "LEAN_APPROVE", "score": 5.0},
            "CHAOS": {"axiom": "A10", "stance": "ABSTAIN", "score": 0.0},
        },
        "animate_synthetic_counts": False,
    },
]


def _truncate_word_boundary(text: str, max_len: int) -> str:
    """Truncate cleanly on a word boundary with ellipsis when exceeding `max_len`."""
    if max_len <= 0 or len(text) <= max_len:
        return text
    if max_len == 1:
        return text[:1]
    limit = max_len - 1
    prefix = text[:limit]
    cut = prefix.rfind(" ")
    if cut >= int(limit * 0.6):
        prefix = prefix[:cut]
    cleaned = prefix.rstrip(" \t\r\n.,;:-")
    if not cleaned:
        cleaned = text[:limit].rstrip()
    return cleaned + "…"


def _sanitize_text(val: Any, *, max_len: int = 800, word_boundary: bool = True) -> str:
    norm = unicodedata.normalize("NFKC", "" if val is None else str(val))
    cleaned = _SANITIZE_RE.sub(" [redacted] ", norm).strip()
    if word_boundary:
        return _truncate_word_boundary(cleaned, max_len)
    return cleaned[:max_len]


def _resolve_d15_total(state: Dict[str, Any]) -> Any:
    """Resolve D15 broadcast total across flat state.json and nested fallback shapes."""
    if state.get("d15_total_broadcasts") is not None:
        return state["d15_total_broadcasts"]
    body = state.get("body") or {}
    if body.get("d15_broadcast_count") is not None:
        return body["d15_broadcast_count"]
    d15 = state.get("d15") or {}
    if d15.get("total_broadcasts") is not None:
        return d15["total_broadcasts"]
    return "?"


def default_fetch_text(url: str, tail_bytes: int = 0) -> str:  # pragma: no cover
    headers = {"User-Agent": "elpida-studio-floor-builder/1.0"}
    if tail_bytes > 0:
        headers["Range"] = f"bytes=-{int(tail_bytes)}"
    req = Request(url, headers=headers, method="GET")
    with urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_jsonl_tail(raw: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for line in str(raw or "").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def compute_semantic_state_hash(
    state: Dict[str, Any],
    d15_latest: Optional[Dict[str, Any]],
    answers: Sequence[Dict[str, Any]],
) -> str:
    """Hash semantic telemetry excluding volatile `captured_at`/`updated_at` clocks."""
    body = state.get("body") or {}
    mind = state.get("mind") or {}
    d15 = state.get("d15") or {}
    freshness = state.get("freshness") or {}
    normalized = {
        "body_cycle": body.get("cycle"),
        "body_coherence": body.get("coherence"),
        "body_rhythm": body.get("rhythm"),
        "dominant_axiom": body.get("dominant_axiom"),
        "shadow_frequency": body.get("shadow_frequency"),
        "body_stale": (freshness.get("body") or {}).get("stale"),
        "mind_cycle": mind.get("cycle"),
        "mind_mood": mind.get("ark_mood"),
        "d15_total": _resolve_d15_total(state),
        "d15_latest_id": (d15_latest or {}).get("broadcast_id"),
        "d15_latest_verdict": ((d15_latest or {}).get("governance") or {}).get("verdict"),
        "answer_ids": [a.get("id") or a.get("question_id") for a in answers[-20:]],
    }
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _normalize_seat_entry(raw_name: Any, info: Dict[str, Any]) -> Dict[str, Any]:
    name = _sanitize_text(raw_name, max_len=24, word_boundary=False)
    stance = _sanitize_text(
        str(info.get("stance") or info.get("vote") or "ABSTAIN").upper(),
        max_len=24,
        word_boundary=False,
    )
    seat_ax = _sanitize_text(
        info.get("seat_axiom") or SEAT_PRIMARY_AXIOMS.get(name.upper(), "?"),
        max_len=16,
        word_boundary=False,
    )
    invoked_ax = _sanitize_text(
        info.get("invoked_axiom") or info.get("axiom") or seat_ax,
        max_len=16,
        word_boundary=False,
    )
    score = info.get("score") if info.get("score") is not None else info.get("weight")
    return {
        "name": name,
        "axiom": seat_ax,
        "invoked_axiom": invoked_ax,
        "stance": stance,
        "score": score,
    }


def _tally_seats(seats: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
    for_cnt = 0
    against_cnt = 0
    abstain_cnt = 0
    veto_cnt = 0
    for info in seats.values():
        stance = str(info.get("stance") or "").upper()
        if stance in ("APPROVE", "LEAN_APPROVE"):
            for_cnt += 1
        elif stance in ("REJECT", "LEAN_REJECT", "VETO"):
            against_cnt += 1
            if stance == "VETO":
                veto_cnt += 1
        else:
            abstain_cnt += 1
    return {
        "for": for_cnt,
        "against": against_cnt,
        "abstain": abstain_cnt,
        "veto": veto_cnt,
    }


def _format_live_anchor_cassette(state: Dict[str, Any], d15_latest: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    body = state.get("body") or {}
    d15_rec = d15_latest or {}
    gov = d15_rec.get("governance") or {}
    rate = gov.get("approval_rate", 0.60)
    try:
        is_int_pct = isinstance(rate, int) and not isinstance(rate, bool)
        f_rate = float(rate)
        mass = (f_rate / 100.0) if (is_int_pct or abs(f_rate) > 1.0) else f_rate
    except (TypeError, ValueError):
        mass = 0.60

    bid = _sanitize_text(d15_rec.get("broadcast_id") or "unreported", max_len=32, word_boundary=False)
    utc = _sanitize_text(d15_rec.get("timestamp") or "unreported", max_len=40, word_boundary=False)
    d15_body = d15_rec.get("body") if isinstance(d15_rec.get("body"), dict) else {}
    cycle = (
        d15_rec.get("body_cycle")
        if d15_rec.get("body_cycle") is not None
        else (d15_body.get("cycle") if d15_body.get("cycle") is not None else body.get("cycle"))
    )
    ax_tension = d15_rec.get("axioms_in_tension")
    own_ax = ax_tension[0] if isinstance(ax_tension, list) and ax_tension else None
    ax = _sanitize_text(
        own_ax or d15_rec.get("axiom") or body.get("dominant_axiom") or "A0",
        max_len=16,
        word_boundary=False,
    )

    seats: Dict[str, Dict[str, Any]] = {}
    parl_votes = gov.get("parliament_votes")
    if not isinstance(parl_votes, dict) or not parl_votes:
        parl_votes = (d15_rec.get("body") or {}).get("parliament_votes")
    if isinstance(parl_votes, dict) and parl_votes:
        for raw_name, info in parl_votes.items():
            if isinstance(info, dict):
                norm = _normalize_seat_entry(raw_name, info)
                seats[norm["name"]] = {
                    "axiom": norm["axiom"],
                    "invoked_axiom": norm["invoked_axiom"],
                    "stance": norm["stance"],
                    "score": norm["score"],
                }
    else:
        ballots = d15_rec.get("seat_ballots") or []
        if isinstance(ballots, list):
            for ballot in ballots:
                if isinstance(ballot, dict) and ballot.get("seat"):
                    norm = _normalize_seat_entry(ballot["seat"], ballot)
                    seats[norm["name"]] = {
                        "axiom": norm["axiom"],
                        "invoked_axiom": norm["invoked_axiom"],
                        "stance": norm["stance"],
                        "score": norm["score"],
                    }

    gap: Optional[float]
    if seats:
        tally = _tally_seats(seats)
        for_cnt = tally["for"]
        against_cnt = tally["against"]
        abstain_cnt = tally["abstain"]
        total = max(1, for_cnt + against_cnt + abstain_cnt)
        headcount = f"{for_cnt}-{against_cnt}-{abstain_cnt}" if abstain_cnt else f"{for_cnt}-{against_cnt}"
        gap = round(mass - (float(for_cnt) / float(total)), 4)
    elif gov.get("headcount_for") is not None:
        for_cnt = int(gov.get("headcount_for") or 0)
        against_cnt = int(gov.get("headcount_against") or 0)
        abstain_cnt = int(gov.get("abstain_count") or 0)
        total = max(1, for_cnt + against_cnt + abstain_cnt)
        headcount = f"{for_cnt}-{against_cnt}-{abstain_cnt}" if abstain_cnt else f"{for_cnt}-{against_cnt}"
        gap = round(mass - (float(for_cnt) / float(total)), 4)
    else:
        headcount = "unreported"
        gap = None

    verdict_s = _sanitize_text(gov.get("verdict") or "PROCEED", max_len=24, word_boundary=False)
    gap_txt = "unreported" if gap is None else f"{gap:+.2f}"
    return {
        "slot": "5",
        "cassette_id": "CASSETTE_05_LIVE_ANCHOR",
        "broadcast_id": bid,
        "utc": utc,
        "body_cycle": cycle if cycle is not None else "?",
        "axiom": ax,
        "chladni_nm": [15, 8],
        "headcount": headcount,
        "conviction_mass": round(mass, 4),
        "hollow_gap": gap,
        "banner": f"LIVE ANCHOR ({bid}) — verdict={verdict_s} mass={round(mass, 2)} (gap={gap_txt})",
        "phenomenon": "Live current-breath anchor uniting offline replay with real-time organism telemetry.",
        "seats": seats,
        "animate_synthetic_counts": False,
    }


def _shadow_split(state: Dict[str, Any]) -> Dict[str, Any]:
    raw = ((state.get("body") or {}).get("shadow_frequency") or {})
    counts = {ax: int(raw.get(ax, 0) or 0) for ax in ("A7", "A11", "A12", "A13", "A14", "A16")}
    total = max(1, sum(counts.values()))
    loud_sum = counts["A14"] + counts["A16"] + counts["A11"]
    quiet_sum = counts["A13"] + counts["A12"] + counts["A7"]
    pcts = {ax: round(100.0 * val / total, 1) for ax, val in counts.items()}
    return {
        "counts": counts,
        "total": sum(counts.values()),
        "pcts": pcts,
        "loud_pct": round(100.0 * loud_sum / total, 1),
        "quiet_pct": round(100.0 * quiet_sum / total, 1),
    }


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).replace("</", "<\\/")


def _render_seat_strip_html(seats: Dict[str, Dict[str, Any]]) -> str:
    if not seats:
        return '<div class="sub">Per-seat ballots unreported for this broadcast.</div>'
    chips: List[str] = []
    for name, info in seats.items():
        ax = html.escape(str(info.get("axiom") or SEAT_PRIMARY_AXIOMS.get(name, "?")))
        stance = str(info.get("stance") or "?").upper()
        score = info.get("score")
        score_txt = "—" if score is None else f"{score}"
        flag = ""
        if stance == "VETO":
            flag = " VETO"
        elif stance == "REJECT":
            flag = " REJECT"
        elif stance == "LEAN_REJECT":
            flag = " LEAN_REJECT"
        elif stance == "ABSTAIN":
            flag = " ABSTAIN"
        chips.append(
            f'<div class="seat"><span>{html.escape(name)} [{ax}]</span>'
            f'<strong>{html.escape(score_txt)}{html.escape(flag)}</strong></div>'
        )
    return "".join(chips)


def _render_answers_html(answers: Sequence[Dict[str, Any]]) -> str:
    if not answers:
        return '<div class="sub">No sanitized Seam 3 chamber answers recorded yet in window.</div>'
    rows: List[str] = []
    for ans in list(reversed(answers))[:5]:
        qid = html.escape(_sanitize_text(ans.get("question_id") or ans.get("id") or "?", max_len=48, word_boundary=False))
        cyc = html.escape(str(ans.get("body_cycle") or ans.get("cycle") or "?"))
        verdict = html.escape(_sanitize_text(ans.get("verdict") or "RECORDED", max_len=24, word_boundary=False))
        prose = html.escape(_sanitize_text(ans.get("answer") or "", max_len=240, word_boundary=True))
        v2_bits: List[str] = []
        if ans.get("conviction_mass") is not None:
            v2_bits.append(f"mass={ans['conviction_mass']}")
        if ans.get("hollow_unanimity_gap") is not None:
            v2_bits.append(f"gap={ans['hollow_unanimity_gap']}")
        if ans.get("d15_broadcast_id"):
            v2_bits.append(f"d15={ans['d15_broadcast_id']}")
        meta_suffix = f" · {' · '.join(html.escape(b) for b in v2_bits)}" if v2_bits else ""
        rows.append(
            f'<div class="ans"><div><strong>{qid}</strong> · c{cyc} · {verdict}{meta_suffix}</div>'
            f'<div class="sub">{prose}</div></div>'
        )
    return "".join(rows)


def build_studio_floor(
    *,
    out_dir: Path,
    fetch_text: Callable[[str, int], str] = default_fetch_text,
    fixture_dir: Optional[Path] = None,
    built_at_utc: Optional[str] = None,
) -> Dict[str, Any]:
    """Build complete Studio Floor Pages artifact into `out_dir` (offline fixture or live S3 GET)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    built_utc = built_at_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if fixture_dir is not None:
        state_raw = (fixture_dir / "state.json").read_text(encoding="utf-8")
        d15_raw = (fixture_dir / "broadcasts.jsonl").read_text(encoding="utf-8")
        ans_path = fixture_dir / "answers.jsonl"
        answers_raw = ans_path.read_text(encoding="utf-8") if ans_path.exists() else ""
    else:  # pragma: no cover - live CI fetch
        state_raw = fetch_text(STATE_URL, 0)
        d15_raw = fetch_text(D15_URL, 131072)
        try:
            answers_raw = fetch_text(ANSWERS_URL, 131072)
        except HTTPError as exc:
            if exc.code in (403, 404, 416):
                answers_raw = ""
            else:
                raise

    state = json.loads(state_raw)
    d15_rows = parse_jsonl_tail(d15_raw)
    d15_latest = d15_rows[-1] if d15_rows else None
    raw_answers = parse_jsonl_tail(answers_raw)

    sanitized_answers: List[Dict[str, Any]] = []
    for row in raw_answers[-25:]:
        raw_ballots = row.get("seat_ballots")
        sanitized_ballots: List[Dict[str, Any]] = []
        if isinstance(raw_ballots, list):
            for ballot in raw_ballots[:12]:
                if isinstance(ballot, dict) and ballot.get("seat"):
                    b_seat = _sanitize_text(ballot.get("seat"), max_len=24, word_boundary=False)
                    b_ax = _sanitize_text(
                        ballot.get("seat_axiom") or SEAT_PRIMARY_AXIOMS.get(b_seat, "?"),
                        max_len=16,
                        word_boundary=False,
                    )
                    i_ax = _sanitize_text(
                        ballot.get("invoked_axiom") or ballot.get("axiom") or b_ax,
                        max_len=16,
                        word_boundary=False,
                    )
                    b_stance = _sanitize_text(
                        str(ballot.get("stance") or ballot.get("vote") or "?").upper(),
                        max_len=24,
                        word_boundary=False,
                    )
                    b_score = ballot.get("score") if ballot.get("score") is not None else ballot.get("weight")
                    sanitized_ballots.append({
                        "seat": b_seat,
                        "seat_axiom": b_ax,
                        "invoked_axiom": i_ax,
                        "stance": b_stance,
                        "score": b_score,
                    })
        rec: Dict[str, Any] = {
            "schema_version": row.get("schema_version", 1),
            "id": _sanitize_text(row.get("id") or "", max_len=64, word_boundary=False),
            "issue_number": row.get("issue_number"),
            "question_id": _sanitize_text(row.get("question_id") or "", max_len=64, word_boundary=False),
            "author": _sanitize_text(row.get("author") or "anonymous", max_len=48, word_boundary=False),
            "body_cycle": row.get("body_cycle") if row.get("body_cycle") is not None else row.get("cycle"),
            "answered_at_utc": _sanitize_text(row.get("answered_at_utc") or row.get("timestamp") or "", max_len=40, word_boundary=False),
            "verdict": _sanitize_text(row.get("verdict") or "RECORDED", max_len=32, word_boundary=False),
            "conviction_mass": row.get("conviction_mass"),
            "hollow_unanimity_gap": row.get("hollow_unanimity_gap"),
            "d15_broadcast_id": _sanitize_text(row.get("d15_broadcast_id") or "", max_len=32, word_boundary=False) or None,
            "answer": _sanitize_text(row.get("answer") or "", max_len=360, word_boundary=True),
            "authorizes_nothing": True,
        }
        if sanitized_ballots:
            rec["seat_ballots"] = sanitized_ballots
        if row.get("canonical_sha256"):
            rec["canonical_sha256"] = _sanitize_text(row.get("canonical_sha256"), max_len=80, word_boundary=False)
        if row.get("firewall_sha"):
            rec["firewall_sha"] = _sanitize_text(row.get("firewall_sha"), max_len=64, word_boundary=False)
        sanitized_answers.append(rec)

    live_anchor = _format_live_anchor_cassette(state, d15_latest)
    cassettes = list(STATIC_CASSETTES) + [live_anchor]
    shadow = _shadow_split(state)
    semantic_hash = compute_semantic_state_hash(state, d15_latest, sanitized_answers)

    body_raw = state.get("body")
    body = dict(body_raw) if isinstance(body_raw, dict) else {}
    if isinstance(body.get("true_zombie_axioms"), list):
        filtered_zombies = [
            ax for ax in body["true_zombie_axioms"]
            if str(ax).strip().upper() not in _NON_VOTING_SHADOW_AXIOMS
        ]
        body["true_zombie_axioms"] = filtered_zombies
        if "true_zombie_count" in body:
            body["true_zombie_count"] = len(filtered_zombies)

    mind = state.get("mind") or {}
    freshness_body_stale = ((state.get("freshness") or {}).get("body") or {}).get("stale")
    captured_at = _sanitize_text(state.get("captured_at") or built_utc, max_len=40, word_boundary=False)
    is_live = freshness_body_stale is False
    status_label = "LIVE" if is_live else f"SNAPSHOT @ {captured_at}"

    # 1. .nojekyll & robots.txt
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    (out_dir / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")

    # 2. state.json, answers.json, cassettes.json
    state_bundle = {
        **state,
        "authorizes_nothing": True,
        "read_only": True,
        "semantic_hash": semantic_hash,
        "source_url": STATE_URL,
    }
    if isinstance(body_raw, dict):
        state_bundle["body"] = body
    raw_latest_d15 = state.get("latest_d15")
    if isinstance(raw_latest_d15, dict) and isinstance(raw_latest_d15.get("text_excerpt"), str):
        latest_copy = dict(raw_latest_d15)
        exc = latest_copy["text_excerpt"].strip()
        if len(exc) >= 120 and not exc.endswith((".", "!", "?", "…")):
            cut = exc.rfind(" ")
            if cut >= int(len(exc) * 0.6):
                latest_copy["text_excerpt"] = exc[:cut].rstrip(" \t\r\n.,;:-") + "…"
        state_bundle["latest_d15"] = latest_copy
    answers_bundle = {
        "schema": "elpida.guest-chamber.answers/v1",
        "authorizes_nothing": True,
        "count": len(sanitized_answers),
        "answers": sanitized_answers,
    }
    cassettes_bundle = {
        "schema_version": "elpida.diegetic.cassette.v0.2",
        "authorizes_nothing": True,
        "read_only": True,
        "binding_rule": "STRUCTURED_AXIOM_ID_ONLY_NEVER_LLM_PROSE",
        "voices": VOICES,
        "anti_altar": {
            "c51_d10": "c51 D10: Treating an observation dashboard as an altar replaces falsification with ambient ritual.",
            "c48_d14": "c48 D14: Keep the cut that exposes missing evidence; discard ornament that flatters completeness.",
        },
        "shadow_split": shadow,
        "cassettes": cassettes,
    }
    (out_dir / "state.json").write_text(json.dumps(state_bundle, indent=2), encoding="utf-8")
    (out_dir / "answers.json").write_text(json.dumps(answers_bundle, indent=2), encoding="utf-8")
    (out_dir / "cassettes.json").write_text(json.dumps(cassettes_bundle, indent=2), encoding="utf-8")

    # 3. Machine-readable companions: llms.txt, llms-full.txt, live.txt, live.md
    body_cyc = body.get("cycle", "?")
    coh = body.get("coherence", "?")
    mind_cyc = mind.get("cycle", "?")
    mood = _sanitize_text(mind.get("ark_mood") or "?", max_len=24, word_boundary=False)
    d15_tot = _resolve_d15_total(state)

    live_summary_lines = [
        f"# Elpida One-Link Studio Floor ({status_label})",
        "AUTHORIZES_NOTHING: true",
        f"Semantic-Hash: {semantic_hash}",
        f"Captured-UTC: {captured_at}",
        "",
        f"BODY: cycle={body_cyc} | coherence={coh} | dominant={_sanitize_text(body.get('dominant_axiom') or '?')} | freshness.body.stale={freshness_body_stale}",
        f"MIND: cycle={mind_cyc} | mood={mood}",
        f"D15: total_broadcasts={d15_tot} | latest={live_anchor['broadcast_id']} | headcount={live_anchor['headcount']} | conviction_mass={live_anchor['conviction_mass']} | hollow_gap={live_anchor['hollow_gap']}",
        f"Shadow-Split (sum={shadow['total']}): Loud={shadow['loud_pct']}% (A14={shadow['pcts']['A14']}%, A16={shadow['pcts']['A16']}%, A11={shadow['pcts']['A11']}%) | Quiet={shadow['quiet_pct']}% (A13={shadow['pcts']['A13']}%, A12={shadow['pcts']['A12']}%, A7={shadow['pcts']['A7']}%)",
        "P055 Note: A7 is structurally unseated in the 10-node Parliament (non-voting shadow axiom, not a dead voting seat).",
        "",
        "## Machine-Readable Endpoints (GET only, zero auth)",
        f"- ./llms.txt ({PAGES_BASE}llms.txt)",
        f"- ./llms-full.txt ({PAGES_BASE}llms-full.txt)",
        f"- ./live.md ({PAGES_BASE}live.md)",
        f"- ./live.txt ({PAGES_BASE}live.txt)",
        f"- ./state.json ({PAGES_BASE}state.json)",
        f"- ./cassettes.json ({PAGES_BASE}cassettes.json)",
        f"- ./answers.json ({PAGES_BASE}answers.json)",
        "",
        "## Public Knock Door (#1807 Graded -> +AB Admitted)",
        f"- {KNOCK_URL}",
    ]
    live_md = "\n".join(live_summary_lines) + "\n"
    (out_dir / "live.md").write_text(live_md, encoding="utf-8")
    (out_dir / "live.txt").write_text(live_md, encoding="utf-8")

    llms_txt = "\n".join([
        "# Elpida Public Guest Chamber — Studio Floor",
        "> Keyless, read-only constitutional observation & moderated Guest Chamber knock door. AUTHORIZES_NOTHING: true.",
        "",
        f"- Status: {status_label} (BODY c{body_cyc}, coherence={coh}, MIND c{mind_cyc} {mood}, D15={d15_tot})",
        f"- Latest D15 Hollow Unanimity Gap: {live_anchor['hollow_gap']} ({live_anchor['headcount']} headcount vs {live_anchor['conviction_mass']} mass)",
        "",
        "## Endpoints",
        f"- [Live Telemetry (Markdown)]({PAGES_BASE}live.md): Current BODY/MIND/D15 snapshot and shadow split.",
        f"- [Live Telemetry (JSON)]({PAGES_BASE}state.json): Full read-only world state JSON.",
        f"- [Ring-1 Governance Cassettes]({PAGES_BASE}cassettes.json): CASSETTE_01..05 ballots, #1807 scores, and voice ratios.",
        f"- [Guest Chamber Answers]({PAGES_BASE}answers.json): Lane-C-sanitized Seam 3 parliamentary verdicts.",
        f"- [Submit a Tension (Issue Form)]({KNOCK_URL}): #1807 firewall graded; S3 admission on Architect +AB.",
        "",
        "## Plain-English Glossary",
        "- Conviction mass (0-1) vs Headcount (for-against-abstain): weighted parliamentary support vs raw yes count; hollow_gap = conviction_mass - headcount_yes_ratio (negative flags shallow unanimity).",
        "- Coherence (0-1) & Seat Weight (-15 to +10): alignment score across 10 voting seats (A0-A6, A8-A10); -15 marks a VETO.",
        "- Seam 3 / Lane-C-sanitized: public S3 answer delivery stripped of hidden HTML/XML/injection tokens.",
        "- Ring-1 vs P055: Ring-1 reads live S3/repo state; P055 separates unseated shadow axioms (A7, A11-A14, A16) from dead voting seats.",
        "- #1807 Firewall & Architect +AB: automated math/hygiene screening followed by explicit maintainer review before S3 admission.",
        "- How to knock: submitting a tension requires a GitHub account (via the Issue Form), passes automated #1807 screening, and enters Parliament only after maintainer review.",
    ]) + "\n"
    (out_dir / "llms.txt").write_text(llms_txt, encoding="utf-8")

    llms_full = llms_txt + "\n" + live_md + "\n## CASSETTE_01..05\n```json\n" + json.dumps(cassettes, indent=2) + "\n```\n"
    (out_dir / "llms-full.txt").write_text(llms_full, encoding="utf-8")

    # 4. Pre-rendered Diegetic Instrument v0.2 index.html (<= 50 KB)
    # Note: keep answers out of embedded_json so 25 full v2 answers never breach 50 KB;
    # initial answers are pre-rendered in #answersPanel and refreshed via ./answers.json.
    embedded_json = _safe_json_for_script({
        "cassettes": cassettes,
        "voices": VOICES,
        "shadow": shadow,
        "live_md_text": live_md,
        "llms_url": PAGES_BASE + "llms.txt",
    })
    seat_html = _render_seat_strip_html(live_anchor["seats"])
    answers_html = _render_answers_html(sanitized_answers)
    cass_btns = "".join(
        f'<button type="button" data-slot="{html.escape(c["slot"])}">[{html.escape(c["slot"])}] {html.escape(c["broadcast_id"][:7])}</button>'
        for c in cassettes
    )

    index_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self' https://elpida-external-interfaces.s3.eu-north-1.amazonaws.com; img-src 'self' data:;">
<link rel="alternate" type="text/plain" href="./llms.txt">
<link rel="alternate" type="text/markdown" href="./live.md">
<link rel="alternate" type="application/json" href="./state.json">
<title>Elpida Studio Floor — Diegetic Instrument v0.2 (AUTHORIZES_NOTHING: true)</title>
<style>
:root{{--bg:#080c12;--panel:#101722;--line:#26364a;--teal:#38d6c4;--amber:#f5b041;--warn:#ff6b35;--text:#e2ebf4;--muted:#8fa3b8;--mono:ui-monospace,Consolas,monospace}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:var(--bg);color:var(--text);font-family:var(--mono);font-size:12px;line-height:1.45;padding:12px}}
.wrap{{max-width:1180px;margin:0 auto;display:grid;gap:10px}}
.panel{{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:10px 12px}}
.top{{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px}}
.pill{{display:inline-block;padding:2px 7px;border-radius:4px;background:rgba(56,214,196,.16);border:1px solid var(--teal);color:var(--teal);font-weight:700}}
.pill.warn{{background:rgba(245,176,65,.14);border-color:var(--amber);color:var(--amber)}}
.grid2{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:10px}}
.seats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:6px;margin-top:8px}}
.seat{{display:flex;justify-content:space-between;padding:4px 6px;border:1px solid var(--line);border-radius:4px;font-size:11px}}
.barwrap{{display:flex;height:14px;border-radius:4px;overflow:hidden;border:1px solid var(--line);margin:8px 0}}
.loud{{background:var(--teal)}}.quiet{{background:var(--amber)}}
.dock{{display:flex;flex-wrap:wrap;gap:8px;align-items:center}}
a.btn,button{{font-family:var(--mono);font-size:11.5px;color:var(--text);background:rgba(255,255,255,.05);border:1px solid var(--line);border-radius:4px;padding:6px 10px;text-decoration:none;cursor:pointer}}
a.btn.primary{{border-color:var(--teal);color:var(--teal);font-weight:700}}
button.active,button:hover,a.btn:hover{{border-color:var(--teal);color:var(--teal)}}
.sub{{color:var(--muted);font-size:11px}}
.ans{{border-top:1px solid var(--line);padding-top:6px;margin-top:6px}}
canvas{{width:100%;max-height:140px;background:#05080d;border:1px solid var(--line);border-radius:4px;display:block;margin-top:8px}}
pre{{white-space:pre-wrap;font-size:11px;background:#05080d;border:1px solid var(--line);padding:8px;border-radius:4px;max-height:220px;overflow:auto}}
</style>
</head>
<body>
<main class="wrap" id="static-telemetry-snapshot">
  <section class="panel top" id="zone-pulse">
    <div>
      <span class="pill" id="livePill">{html.escape(status_label)}</span>
      <strong style="margin-left:8px;color:var(--teal)">ELPIDA STUDIO FLOOR · DIEGETIC INSTRUMENT v0.2</strong>
      <span class="sub">[AUTHORIZES_NOTHING: true]</span>
    </div>
    <div id="pulseMetrics" class="sub">
      BODY c{html.escape(str(body_cyc))} · Coherence {html.escape(str(coh))} · MIND c{html.escape(str(mind_cyc))} ({html.escape(mood)}) · D15 {html.escape(str(d15_tot))} · Captured {html.escape(captured_at)}
    </div>
  </section>

  <section class="grid2">
    <div class="panel" id="zone-verdict">
      <div class="top">
        <strong>HOLLOW UNANIMITY GAUGE</strong>
        <span class="pill warn" id="gapBadge">{("Gap " + f"{live_anchor['hollow_gap']:+.2f}") if live_anchor["hollow_gap"] is not None else "Gap unreported"}</span>
      </div>
      <div id="verdictSummary" style="margin-top:6px">
        Headcount {html.escape(str(live_anchor["headcount"]))} vs Conviction Mass {html.escape(str(live_anchor["conviction_mass"]))} · {html.escape(live_anchor["banner"])}
      </div>
      <div class="seats" id="seatStrip">{seat_html}</div>
    </div>

    <div class="panel" id="zone-shadow">
      <div class="top">
        <strong>LIVE SHADOW FREQUENCY SPLIT</strong>
        <span class="sub">Loud {shadow["loud_pct"]}% vs Quiet {shadow["quiet_pct"]}% (sum={shadow["total"]})</span>
      </div>
      <div class="barwrap" aria-label="Shadow triad proportions">
        <div class="loud" style="width:{shadow["loud_pct"]}%"></div>
        <div class="quiet" style="width:{shadow["quiet_pct"]}%"></div>
      </div>
      <div id="shadowDetail" class="sub">
        Loud Triad: A14 {shadow["pcts"]["A14"]}% · A16 {shadow["pcts"]["A16"]}% · A11 {shadow["pcts"]["A11"]}% | Quiet Triad: A13 {shadow["pcts"]["A13"]}% · A12 {shadow["pcts"]["A12"]}% · A7 {shadow["pcts"]["A7"]}%
      </div>
      <div class="sub" style="margin-top:6px">
        P055 Note: Unseated A7 is a non-voting shadow axiom rather than a dead voting seat.
      </div>
      <canvas id="chladni" width="520" height="140"></canvas>
    </div>
  </section>

  <section class="panel dock" id="zone-dock">
    <a class="btn primary" href="{html.escape(KNOCK_URL)}">Knock / Submit a Tension</a>
    <span class="sub">Auto-graded by #1807 Epistemic Firewall · Admitted on Architect +AB</span>
    <button type="button" id="btnCopyLlms">Copy /llms.txt for AI Agents</button>
    <a class="btn" href="./live.md">/live.md (Plain Text Truth)</a>
    <a class="btn" href="./llms.txt">/llms.txt</a>
    <a class="btn" href="./cassettes.json">/cassettes.json</a>
  </section>

  <section class="panel" id="zone-replay">
    <div class="top">
      <div class="dock" id="cassButtons">{cass_btns}</div>
      <div class="dock">
        <button type="button" id="btnTabAnswers">CHAMBER ANSWERS ({len(sanitized_answers)})</button>
        <button type="button" id="btnAudio">[M] Audio: MUTED</button>
        <button type="button" id="btnPoll">Refresh CORS GET</button>
        <button type="button" id="btnTruth">[T] Raw /live.md</button>
      </div>
    </div>
    <div id="answersPanel" style="margin-top:8px">{answers_html}</div>
    <pre id="truthBox" style="display:none;margin-top:8px"></pre>
  </section>

  <section class="panel" id="zone-legend">
    <strong>PLAIN-ENGLISH GLOSSARY</strong>
    <div class="sub" style="margin-top:4px">1. <strong>Conviction mass (0-1) vs Headcount</strong>: weighted approval vs raw for-against-abstain tally; Hollow gap = conviction_mass - headcount_yes_ratio (negative values flag shallow unanimity).</div>
    <div class="sub">2. <strong>Coherence (0-1) &amp; Seat weight (-15 to +10)</strong>: alignment across 10 voting seats (A0-A6, A8-A10); -15 signals a constitutional VETO.</div>
    <div class="sub">3. <strong>Seam 3 &amp; Lane-C-sanitized</strong>: public S3 answer delivery scrubbed of hidden HTML/XML/injection tokens before publication.</div>
    <div class="sub">4. <strong>Ring-1 vs P055</strong>: Ring-1 mirrors live S3 telemetry; P055 keeps unseated shadow axioms (A7, A11-A14, A16) distinct from voting-seat health.</div>
    <div class="sub">5. <strong>#1807 Firewall &amp; Architect +AB</strong>: automated hygiene/factual screening plus explicit human maintainer review before S3 enqueue.</div>
    <div class="sub">6. <strong>How to knock</strong>: Submitting a tension requires a GitHub account (via the Issue Form), passes automated #1807 screening, and enters Parliament only after maintainer review.</div>
  </section>
</main>

<script id="elpida-floor-data" type="application/json">{embedded_json}</script>
<script>
(() => {{
  "use strict";
  const rawEl = document.getElementById("elpida-floor-data");
  const data = JSON.parse(rawEl ? rawEl.textContent : "{{}}");
  const cassettes = Array.isArray(data.cassettes) ? data.cassettes : [];
  const voices = Array.isArray(data.voices) ? data.voices : [];
  let active = cassettes[cassettes.length - 1] || null;
  let audioCtx = null;
  let muted = true;

  function renderSeats(cass) {{
    const strip = document.getElementById("seatStrip");
    if (!strip || !cass) return;
    const entries = cass.seats ? Object.entries(cass.seats) : [];
    if (!entries.length) {{
      const empty = document.createElement("div");
      empty.className = "sub";
      empty.textContent = "Per-seat ballots unreported for this broadcast.";
      strip.replaceChildren(empty);
      return;
    }}
    const nodes = [];
    for (const [name, info] of entries) {{
      const card = document.createElement("div");
      card.className = "seat";
      const left = document.createElement("span");
      left.textContent = name + " [" + (info.axiom || "?") + "]";
      const right = document.createElement("strong");
      const sc = info.score === null || info.score === undefined ? "—" : String(info.score);
      const st = String(info.stance || "").toUpperCase();
      const flg = (st === "VETO" || st === "REJECT") ? " VETO" : (st === "LEAN_REJECT" ? " LEAN_REJECT" : (st === "ABSTAIN" ? " ABSTAIN" : ""));
      right.textContent = sc + flg;
      card.append(left, right);
      nodes.push(card);
    }}
    strip.replaceChildren(...nodes);
  }}

  function drawChladni(cass) {{
    const cv = document.getElementById("chladni");
    if (!cv || !cass) return;
    const ctx = cv.getContext("2d");
    if (!ctx) return;
    const w = cv.width, h = cv.height;
    ctx.clearRect(0, 0, w, h);
    const nm = Array.isArray(cass.chladni_nm) ? cass.chladni_nm : [15, 8];
    const n = Number(nm[0] || 5), m = Number(nm[1] || 3);
    ctx.fillStyle = "#38d6c4";
    for (let x = 0; x < w; x += 6) {{
      const u = x / w;
      const yv = Math.sin(Math.PI * n * u) * Math.cos(Math.PI * m * u);
      const y = (h * 0.5) + yv * (h * 0.36);
      ctx.fillRect(x, y, 3, 2);
    }}
  }}

  function playChord(cass) {{
    if (muted || !cass || !voices.length) return;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    if (!audioCtx) audioCtx = new Ctx();
    if (audioCtx.state === "suspended") audioCtx.resume();
    const now = audioCtx.currentTime;
    const real = new Float32Array([0, 1, 0.35, 0.15]);
    const imag = new Float32Array(4);
    const wave = audioCtx.createPeriodicWave(real, imag);
    voices.slice(0, 3).forEach((v, idx) => {{
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.setPeriodicWave(wave);
      osc.frequency.setValueAtTime(Number(v.hz || 110) * (idx === 0 ? 1 : 1), now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.setTargetAtTime(0.03, now, 0.03);
      gain.gain.setTargetAtTime(0.0001, now + 0.25, 0.06);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(now);
      osc.stop(now + 0.35);
    }});
  }}

  function selectCassette(slot) {{
    const match = cassettes.find((c) => String(c.slot) === String(slot));
    if (!match) return;
    active = match;
    const vs = document.getElementById("verdictSummary");
    const gb = document.getElementById("gapBadge");
    if (vs) vs.textContent = "Headcount " + match.headcount + " vs Conviction Mass " + match.conviction_mass + " · " + match.banner;
    if (gb) {{
      const g = match.hollow_gap;
      gb.textContent = (g === null || g === undefined || Number.isNaN(Number(g))) ? "Gap unreported" : ("Gap " + (Number(g) >= 0 ? "+" : "") + Number(g).toFixed(2));
    }}
    document.querySelectorAll("#cassButtons button").forEach((b) => b.classList.toggle("active", b.dataset.slot === String(slot)));
    renderSeats(match);
    drawChladni(match);
    playChord(match);
  }}

  const box = document.getElementById("cassButtons");
  if (box) {{
    box.addEventListener("click", (ev) => {{
      const btn = ev.target.closest("button[data-slot]");
      if (btn) selectCassette(btn.dataset.slot);
    }});
  }}

  const btnCopy = document.getElementById("btnCopyLlms");
  if (btnCopy) {{
    btnCopy.addEventListener("click", () => {{
      const target = String(data.llms_url || "./llms.txt");
      if (navigator.clipboard && navigator.clipboard.writeText) {{
        navigator.clipboard.writeText(target).then(() => {{ btnCopy.textContent = "Copied /llms.txt URL"; }});
      }} else {{
        btnCopy.textContent = target;
      }}
    }});
  }}

  const btnAudio = document.getElementById("btnAudio");
  if (btnAudio) {{
    btnAudio.addEventListener("click", () => {{
      muted = !muted;
      btnAudio.textContent = muted ? "[M] Audio: MUTED" : "[M] Audio: ON";
      if (!muted && active) playChord(active);
    }});
  }}

  const btnTruth = document.getElementById("btnTruth");
  const truthBox = document.getElementById("truthBox");
  if (btnTruth && truthBox) {{
    truthBox.textContent = String(data.live_md_text || "");
    btnTruth.addEventListener("click", () => {{
      truthBox.style.display = truthBox.style.display === "none" ? "block" : "none";
    }});
  }}

  const btnTabAns = document.getElementById("btnTabAnswers");
  const ansPanel = document.getElementById("answersPanel");
  if (btnTabAns && ansPanel) {{
    btnTabAns.addEventListener("click", () => {{
      fetch("./answers.json", {{ method: "GET", mode: "same-origin" }})
        .then((r) => r.json())
        .then((payload) => {{
          const list = Array.isArray(payload.answers) ? payload.answers : [];
          const cards = list.slice(-5).reverse().map((a) => {{
            const row = document.createElement("div");
            row.className = "ans";
            const head = document.createElement("div");
            const extras = [];
            if (a.conviction_mass !== null && a.conviction_mass !== undefined) extras.push("mass=" + a.conviction_mass);
            if (a.hollow_unanimity_gap !== null && a.hollow_unanimity_gap !== undefined) extras.push("gap=" + a.hollow_unanimity_gap);
            if (a.d15_broadcast_id) extras.push("d15=" + a.d15_broadcast_id);
            head.textContent = (a.question_id || a.id || "?") + " · c" + (a.body_cycle || "?") + " · " + (a.verdict || "RECORDED") + (extras.length ? " · " + extras.join(" · ") : "");
            const sub = document.createElement("div");
            sub.className = "sub";
            sub.textContent = a.answer || "";
            row.append(head, sub);
            return row;
          }});
          if (cards.length) ansPanel.replaceChildren(...cards);
        }})
        .catch(() => {{}});
    }});
  }}

  const btnPoll = document.getElementById("btnPoll");
  if (btnPoll) {{
    btnPoll.addEventListener("click", () => {{
      const getJson = (u, opts) => fetch(u, opts).then((r) => {{
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      }});
      Promise.allSettled([
        getJson("https://elpida-external-interfaces.s3.eu-north-1.amazonaws.com/live/state.json", {{ method: "GET", mode: "cors" }}),
        getJson("./state.json", {{ method: "GET", mode: "same-origin" }}),
      ]).then((results) => {{
        const chosen = results.find((r) => r.status === "fulfilled");
        if (!chosen) return;
        const st = chosen.value || {{}};
        const liveOk = st.freshness && st.freshness.body && st.freshness.body.stale === false;
        const pill = document.getElementById("livePill");
        if (pill) pill.textContent = liveOk ? "LIVE" : ("SNAPSHOT @ " + (st.captured_at || "?"));
        const pm = document.getElementById("pulseMetrics");
        if (pm && st.body && st.mind) {{
          const d15Tot = st.d15_total_broadcasts !== undefined && st.d15_total_broadcasts !== null ? st.d15_total_broadcasts : ((st.body && st.body.d15_broadcast_count !== undefined && st.body.d15_broadcast_count !== null) ? st.body.d15_broadcast_count : ((st.d15 && st.d15.total_broadcasts !== undefined && st.d15.total_broadcasts !== null) ? st.d15.total_broadcasts : "?"));
          pm.textContent = "BODY c" + st.body.cycle + " · Coherence " + st.body.coherence + " · MIND c" + st.mind.cycle + " (" + st.mind.ark_mood + ") · D15 " + d15Tot;
        }}
      }});
    }});
  }}

  if (active) drawChladni(active);
}})();
</script>
</body>
</html>
"""
    (out_dir / "index.html").write_text(index_html, encoding="utf-8")

    # 5. Deprecation redirects for /pulse/ and /spirals/ui/tool/
    for rel_dir, target in (("pulse", "../"), ("spirals/ui/tool", "../../../")):
        redirect_dir = out_dir / rel_dir
        redirect_dir.mkdir(parents=True, exist_ok=True)
        (redirect_dir / "index.html").write_text(
            f'<!DOCTYPE html><meta charset="utf-8"><meta http-equiv="refresh" content="0; url={target}">'
            f'<title>Moved to Studio Floor</title><a href="{target}">Studio Floor</a>',
            encoding="utf-8",
        )

    return {
        "out_dir": str(out_dir),
        "semantic_hash": semantic_hash,
        "index_bytes": len(index_html.encode("utf-8")),
        "status_label": status_label,
        "answers_count": len(sanitized_answers),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover
    parser = argparse.ArgumentParser(description="Build One-Link Studio Floor GitHub Pages artifact")
    parser.add_argument("--out-dir", type=Path, default=Path("_site"))
    parser.add_argument("--fixture-dir", type=Path, default=None)
    parser.add_argument("--hash-only", action="store_true")
    args = parser.parse_args(argv)

    result = build_studio_floor(out_dir=args.out_dir, fixture_dir=args.fixture_dir)
    if args.hash_only:
        print(result["semantic_hash"])
    else:
        print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
