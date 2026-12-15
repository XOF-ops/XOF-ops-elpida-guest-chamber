"""Offline 2/2 verification suite for PR-A3 Studio Floor (Seam 2) & Answers Delivery (Seam 3)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Sequence
from urllib.error import HTTPError

from tools import build_studio_floor, deliver_chamber_answers

ROOT = Path(__file__).resolve().parents[1]


def _sample_state(*, body_stale: Any = False, captured_at: str = "2026-12-15T04:00:00Z") -> Dict[str, Any]:
    return {
        "captured_at": captured_at,
        "body": {
            "cycle": 10517,
            "coherence": 0.9701,
            "rhythm": "SYNTHESIS",
            "dominant_axiom": "A0",
            "shadow_frequency": {
                "A7": 369,
                "A11": 1410,
                "A12": 485,
                "A13": 534,
                "A14": 4512,
                "A16": 3207,
            },
        },
        "mind": {"cycle": 52, "ark_mood": "breaking"},
        "d15": {"total_broadcasts": 1329},
        "freshness": {
            "body": {"stale": body_stale},
            "mind": {"stale": False},
            "head": {"stale": None},
        },
    }


def _sample_d15_latest() -> Dict[str, Any]:
    return {
        "broadcast_id": "64bca0d20b7b",
        "timestamp": "2026-12-13T23:52:46Z",
        "body_cycle": 10416,
        "governance": {
            "verdict": "PROCEED",
            "approval_rate": 0.60,
            "headcount_for": 10,
            "headcount_against": 0,
            "abstain_count": 0,
        },
    }


def _sample_answers() -> List[Dict[str, Any]]:
    return [
        {
            "id": "ans-51",
            "issue_number": 51,
            "question_id": "gh-51-abcdef123456",
            "author": "citizen-1",
            "body_cycle": 10518,
            "answered_at_utc": "2026-12-15T04:15:00Z",
            "verdict": "PROCEED",
            "headcount_for": 10,
            "headcount_against": 0,
            "abstain_count": 0,
            "conviction_mass": 0.60,
            "hollow_unanimity_gap": -0.40,
            "d15_broadcast_id": "64bca0d20b7b",
            "seat_ballots": [
                {"seat": "IANUS", "seat_axiom": "A9", "invoked_axiom": "A4", "stance": "LEAN_APPROVE", "score": 2.9},
                {"seat": "CHAOS", "seat_axiom": "A10", "invoked_axiom": "A10", "stance": "APPROVE", "score": 6.5},
            ],
            "answer": "Measure dissenting scores alongside headcount <!-- comment --> \u202ehidden.",
        }
    ]


def test_build_studio_floor_invariants_size_csp_no_cdn_and_js_syntax(tmp_path: Path) -> None:
    fx = tmp_path / "fixture"
    fx.mkdir()
    (fx / "state.json").write_text(json.dumps(_sample_state(body_stale=False)), encoding="utf-8")
    (fx / "broadcasts.jsonl").write_text(json.dumps(_sample_d15_latest()) + "\n", encoding="utf-8")
    (fx / "answers.jsonl").write_text(json.dumps(_sample_answers()[0]) + "\n", encoding="utf-8")

    out = tmp_path / "_site"
    meta = build_studio_floor.build_studio_floor(out_dir=out, fixture_dir=fx)
    assert meta["index_bytes"] <= 50_000

    for rel in (
        ".nojekyll",
        "robots.txt",
        "index.html",
        "llms.txt",
        "llms-full.txt",
        "live.txt",
        "live.md",
        "state.json",
        "cassettes.json",
        "answers.json",
        "pulse/index.html",
        "spirals/ui/tool/index.html",
    ):
        assert (out / rel).exists(), rel

    raw = (out / "index.html").read_text(encoding="utf-8")
    assert len(raw.encode("utf-8")) <= 50_000
    assert "Content-Security-Policy" in raw
    assert "innerHTML" not in raw
    assert not re.search(r"<script\b[^>]*\bsrc\s*=", raw, re.IGNORECASE)
    assert not re.search(r"<link\b[^>]*href\s*=\s*[\"']https?://", raw, re.IGNORECASE)
    for forbidden in ("POST", "PUT", "DELETE", "PATCH", "supabase", "Poincaré", "Poincare", "Seifert", "small altar", "trapped light", "Loading…", "Loading..."):
        assert forbidden not in raw, forbidden
    for required in (
        'id="static-telemetry-snapshot"',
        "freshness.body.stale === false",
        "IANUS [A9]",
        "CHAOS [A10]",
        "createPeriodicWave",
        "setTargetAtTime",
        "suspended",
        "Promise.allSettled",
        "knock-tension.yml",
        "<!-- comment -->" not in raw and "[redacted]" in raw,
    ):
        if isinstance(required, bool):
            assert required
        else:
            assert required in raw, required

    # Verify strict JSON bundles & semantic hash stability across captured_at clock rotation
    cassettes_bundle = json.loads((out / "cassettes.json").read_text(encoding="utf-8"))
    assert [c["slot"] for c in cassettes_bundle["cassettes"]] == ["1", "2", "3", "4", "5"]
    assert all(c["animate_synthetic_counts"] is False for c in cassettes_bundle["cassettes"])
    assert json.loads((out / "answers.json").read_text(encoding="utf-8"))["count"] == 1

    h1 = build_studio_floor.compute_semantic_state_hash(_sample_state(captured_at="2026-12-15T04:00:00Z"), _sample_d15_latest(), _sample_answers())
    h2 = build_studio_floor.compute_semantic_state_hash(_sample_state(captured_at="2026-12-15T04:05:00Z"), _sample_d15_latest(), _sample_answers())
    assert h1 == h2

    # SNAPSHOT fallback label when stale != false
    out_stale = tmp_path / "_site_stale"
    (fx / "state.json").write_text(json.dumps(_sample_state(body_stale=True, captured_at="2026-12-15T03:00:00Z")), encoding="utf-8")
    stale_meta = build_studio_floor.build_studio_floor(out_dir=out_stale, fixture_dir=fx)
    assert stale_meta["status_label"] == "SNAPSHOT @ 2026-12-15T03:00:00Z"

    # Extract inline JS & check syntax via node --check
    scripts = re.findall(r"<script>\s*(.*?)\s*</script>", raw, re.DOTALL)
    assert len(scripts) == 1
    js_path = tmp_path / "floor_inline.js"
    js_path.write_text(scripts[0], encoding="utf-8")
    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary required for JS syntax verification"
    proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


class _FakeDeliveryGH:
    def __init__(self) -> None:
        self.issues = [
            {"number": 51, "labels": [{"name": "queued-s3"}]},
            {"number": 52, "labels": [{"name": "queued-s3"}, {"name": "answered"}]},
        ]
        self.comments: Dict[int, List[Dict[str, Any]]] = {51: [], 52: []}

    def list_open_queued_issues(self) -> List[Dict[str, Any]]:
        return list(self.issues)

    def list_issue_comments(self, issue_number: int) -> List[Dict[str, Any]]:
        return list(self.comments.get(issue_number, []))

    def create_comment(self, issue_number: int, body: str) -> None:
        self.comments.setdefault(issue_number, []).append({"body": body})

    def add_labels(self, issue_number: int, labels: Sequence[str]) -> None:
        for iss in self.issues:
            if iss["number"] == issue_number:
                have = {l["name"] for l in iss["labels"]}
                for l in labels:
                    if l not in have:
                        iss["labels"].append({"name": l})

    def remove_label(self, issue_number: int, label: str) -> None:
        for iss in self.issues:
            if iss["number"] == issue_number:
                iss["labels"] = [l for l in iss["labels"] if l["name"] != label]


def test_deliver_chamber_answers_matching_sanitization_and_idempotency() -> None:
    gh = _FakeDeliveryGH()
    answers_txt = "\n".join(json.dumps(r) for r in _sample_answers()) + "\n"
    d15_txt = json.dumps(_sample_d15_latest()) + "\n"

    def _fake_fetch(url: str, _tail: int = 0) -> str:
        if "answers.jsonl" in url:
            return answers_txt
        if "broadcasts.jsonl" in url:
            return d15_txt
        raise AssertionError(url)

    delivered = deliver_chamber_answers.deliver_pending_answers(gh=gh, fetch_text=_fake_fetch)
    assert len(delivered) == 1
    assert delivered[0]["issue_number"] == 51
    comment = gh.comments[51][0]["body"]
    assert "IANUS [A9 invoked A4]" in comment
    assert "64bca0d20b7b" in comment
    assert "<!--" not in comment
    assert "\u202e" not in comment
    labels_51 = {l["name"] for l in gh.issues[0]["labels"]}
    assert "answered" in labels_51 and "queued-s3" not in labels_51

    # Re-running is idempotent (Issue 51 now has `answered`, Issue 52 already had `answered`)
    assert deliver_chamber_answers.deliver_pending_answers(gh=gh, fetch_text=_fake_fetch) == []
    assert len(gh.comments[51]) == 1


def test_pr_a3_workflows_pinned_and_legacy_pages_removed() -> None:
    wf_dir = ROOT / ".github" / "workflows"
    assert not (wf_dir / "pages.yml").exists()
    pages_wf = (wf_dir / "pages-publish-floor.yml").read_text(encoding="utf-8")
    deliv_wf = (wf_dir / "chamber-deliver-answers.yml").read_text(encoding="utf-8")
    assert "permissions: {}" in pages_wf
    assert "permissions: {}" in deliv_wf
    assert "actions/deploy-pages@d6db90164ac5ed86f2b6aed7e0febac5b3c0c03e" in pages_wf
    assert "persist-credentials: false" in pages_wf
    assert "persist-credentials: false" in deliv_wf


def test_missing_or_empty_s3_answers_404_416_degrades_cleanly_and_bool_guard(tmp_path: Path) -> None:
    def _fetch_404(url: str, _tail: int = 0) -> str:
        if "state.json" in url:
            return json.dumps(_sample_state(body_stale=False))
        if "broadcasts.jsonl" in url:
            return json.dumps(_sample_d15_latest()) + "\n"
        if "answers.jsonl" in url:
            raise HTTPError(url, 416, "Range Not Satisfiable", None, None)  # type: ignore[arg-type]
        raise AssertionError(url)

    out = tmp_path / "_site_no_answers"
    meta = build_studio_floor.build_studio_floor(out_dir=out, fetch_text=_fetch_404)
    assert meta["answers_count"] == 0
    assert "if (!r.ok)" in (out / "index.html").read_text(encoding="utf-8")

    gh = _FakeDeliveryGH()
    assert deliver_chamber_answers.deliver_pending_answers(gh=gh, fetch_text=_fetch_404) == []
    assert deliver_chamber_answers._match_issue_number({"issue_number": True}) is None
