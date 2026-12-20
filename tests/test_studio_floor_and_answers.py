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
            "parliament_votes": {
                "MNEMOSYNE": {"vote": "APPROVE", "score": 8.0, "seat_axiom": "A0", "axiom": "A0"},
                "HERMES": {"vote": "LEAN_APPROVE", "score": 2.0, "seat_axiom": "A1", "axiom": "A1"},
                "LOGOS": {"vote": "APPROVE", "score": 6.5, "seat_axiom": "A2", "axiom": "A2"},
                "CRITIAS": {"vote": "APPROVE", "score": 7.0, "seat_axiom": "A3", "axiom": "A3"},
                "TECHNE": {"vote": "LEAN_APPROVE", "score": 2.0, "seat_axiom": "A4", "axiom": "A4"},
                "KAIROS": {"vote": "APPROVE", "score": 6.0, "seat_axiom": "A5", "axiom": "A5"},
                "THEMIS": {"vote": "APPROVE", "score": 7.5, "seat_axiom": "A6", "axiom": "A6"},
                "PROMETHEUS": {"vote": "APPROVE", "score": 6.0, "seat_axiom": "A8", "axiom": "A8"},
                "IANUS": {"vote": "LEAN_APPROVE", "score": 2.9, "seat_axiom": "A9", "axiom": "A4"},
                "CHAOS": {"vote": "APPROVE", "score": 6.5, "seat_axiom": "A10", "axiom": "A10"},
            },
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
    assert cassettes_bundle["cassettes"][0]["seats"]["MNEMOSYNE"]["axiom"] == "A0"
    assert cassettes_bundle["cassettes"][0]["seats"]["CRITIAS"]["axiom"] == "A3"
    assert cassettes_bundle["cassettes"][0]["seats"]["KAIROS"]["axiom"] == "A5"
    assert cassettes_bundle["cassettes"][0]["seats"]["THEMIS"]["axiom"] == "A6"
    assert cassettes_bundle["cassettes"][0]["seats"]["PROMETHEUS"]["axiom"] == "A8"
    assert json.loads((out / "answers.json").read_text(encoding="utf-8"))["count"] == 1
    assert 'id="zone-legend"' in raw
    assert "GitHub account" in raw
    assert "## Plain-English Glossary" in (out / "llms.txt").read_text(encoding="utf-8")
    assert "D15=?" not in (out / "llms.txt").read_text(encoding="utf-8")
    assert "total_broadcasts=?" not in (out / "live.md").read_text(encoding="utf-8")
    assert "```\n```" not in (out / "llms-full.txt").read_text(encoding="utf-8")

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


def _parl_votes_811() -> Dict[str, Any]:
    return {
        "MNEMOSYNE": {"vote": "APPROVE", "score": 7.0, "seat_axiom": "A0", "axiom": "A0"},
        "HERMES": {"vote": "APPROVE", "score": 6.5, "seat_axiom": "A1", "axiom": "A1"},
        "LOGOS": {"vote": "LEAN_APPROVE", "score": 4.0, "seat_axiom": "A2", "axiom": "A2"},
        "CRITIAS": {"vote": "ABSTAIN", "score": 0.0, "seat_axiom": "A3", "axiom": "A3"},
        "TECHNE": {"vote": "APPROVE", "score": 6.0, "seat_axiom": "A4", "axiom": "A4"},
        "KAIROS": {"vote": "REJECT", "score": -5.0, "seat_axiom": "A5", "axiom": "A5"},
        "THEMIS": {"vote": "APPROVE", "score": 7.5, "seat_axiom": "A6", "axiom": "A6"},
        "PROMETHEUS": {"vote": "LEAN_APPROVE", "score": 5.0, "seat_axiom": "A8", "axiom": "A8"},
        "IANUS": {"vote": "LEAN_APPROVE", "score": 4.5, "seat_axiom": "A9", "axiom": "A4"},
        "CHAOS": {"vote": "APPROVE", "score": 6.0, "seat_axiom": "A10", "axiom": "A10"},
    }


def _parl_votes_820_veto() -> Dict[str, Any]:
    return {
        "MNEMOSYNE": {"vote": "VETO", "score": -15.0, "seat_axiom": "A0", "axiom": "A0"},
        "HERMES": {"vote": "APPROVE", "score": 8.0, "seat_axiom": "A1", "axiom": "A1"},
        "LOGOS": {"vote": "APPROVE", "score": 7.0, "seat_axiom": "A2", "axiom": "A2"},
        "CRITIAS": {"vote": "APPROVE", "score": 6.0, "seat_axiom": "A3", "axiom": "A3"},
        "TECHNE": {"vote": "APPROVE", "score": 6.5, "seat_axiom": "A4", "axiom": "A4"},
        "KAIROS": {"vote": "APPROVE", "score": 7.0, "seat_axiom": "A5", "axiom": "A5"},
        "THEMIS": {"vote": "APPROVE", "score": 8.0, "seat_axiom": "A6", "axiom": "A6"},
        "PROMETHEUS": {"vote": "APPROVE", "score": 6.0, "seat_axiom": "A8", "axiom": "A8"},
        "IANUS": {"vote": "LEAN_REJECT", "score": -5.0, "seat_axiom": "A9", "axiom": "A9"},
        "CHAOS": {"vote": "APPROVE", "score": 7.0, "seat_axiom": "A10", "axiom": "A10"},
    }


def test_pr_a4_live_ballots_d15_total_shadow_filter_word_truncation_and_v2_answers(tmp_path: Path) -> None:
    fx = tmp_path / "fx"
    fx.mkdir()
    state = _sample_state(body_stale=False)
    state.pop("d15", None)
    state["d15_total_broadcasts"] = 1339
    state["body"]["true_zombie_axioms"] = ["A11", "A12", "A7", "A5"]
    state["body"]["true_zombie_count"] = 4

    b_811 = {
        "broadcast_id": "10e5e7252c28",
        "timestamp": "2026-12-15T12:08:48Z",
        "body_cycle": 11500,
        "governance": {"verdict": "PROCEED", "approval_rate": 0.35, "parliament_votes": _parl_votes_811()},
    }
    b_820 = {
        "broadcast_id": "34d7c16c0eff",
        "timestamp": "2026-12-15T16:03:28Z",
        "body_cycle": 11518,
        "governance": {"verdict": "HALT", "approval_rate": 0.35, "parliament_votes": _parl_votes_820_veto()},
    }

    long_prose = "Constitutional synthesis preserves irreducible normative tension between individual hospitality and collective rigor across thirty deliberate cycles of verification."
    mixed_answers = [
        {
            "id": f"v1-{i}",
            "question_id": f"q-v1-{i}",
            "author": "legacy-guest",
            "cycle": 900 + i,
            "dominant_axiom": "A0",
            "approval_rate": 70,
            "coherence": 0.91,
            "answer": long_prose + " " + ("word " * 90),
            "timestamp": f"2026-11-25T00:{i:02d}:00Z",
        }
        for i in range(28)
    ] + [
        {
            "schema_version": 2,
            "id": "ans-v2-1",
            "question_id": "gh-54-abc123",
            "author": "citizen-v2",
            "cycle": 11520,
            "dominant_axiom": "A4",
            "approval_rate": 35,
            "coherence": 0.94,
            "answer": long_prose,
            "timestamp": "2026-12-15T16:30:00Z",
            "conviction_mass": 0.35,
            "hollow_unanimity_gap": -0.45,
            "d15_broadcast_id": "34d7c16c0eff",
            "canonical_sha256": "a" * 64,
            "firewall_sha": "5be3d86ad3145521cce32fa9aa92d52dd979effc",
            "seat_ballots": [
                {"seat": "MNEMOSYNE", "seat_axiom": "A0", "invoked_axiom": "A0", "vote": "VETO", "weight": -15.0},
                {"seat": "IANUS", "seat_axiom": "A9", "invoked_axiom": "A4", "vote": "LEAN_REJECT", "weight": -5.0},
            ],
        }
    ]

    # Check 8-1-1 on 10e5e7252c28 first
    (fx / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (fx / "broadcasts.jsonl").write_text(json.dumps(b_811) + "\n", encoding="utf-8")
    (fx / "answers.jsonl").write_text("\n".join(json.dumps(r) for r in mixed_answers) + "\n", encoding="utf-8")
    out1 = tmp_path / "_site_811"
    build_studio_floor.build_studio_floor(out_dir=out1, fixture_dir=fx)
    cass_811 = json.loads((out1 / "cassettes.json").read_text(encoding="utf-8"))["cassettes"][4]
    assert cass_811["headcount"] == "8-1-1"
    assert cass_811["conviction_mass"] == 0.35
    assert cass_811["hollow_gap"] == -0.45

    # Check 8-2 (MNEMOSYNE VETO + IANUS LEAN_REJECT) on 34d7c16c0eff + state.json + answers.json + legend
    (fx / "broadcasts.jsonl").write_text(json.dumps(b_811) + "\n" + json.dumps(b_820) + "\n", encoding="utf-8")
    out2 = tmp_path / "_site_820"
    meta2 = build_studio_floor.build_studio_floor(out_dir=out2, fixture_dir=fx)
    assert meta2["index_bytes"] <= 50_000
    cass_820 = json.loads((out2 / "cassettes.json").read_text(encoding="utf-8"))["cassettes"][4]
    assert cass_820["headcount"] == "8-2"
    assert cass_820["seats"]["MNEMOSYNE"]["axiom"] == "A0"
    assert cass_820["seats"]["IANUS"]["stance"] == "LEAN_REJECT"
    index2 = (out2 / "index.html").read_text(encoding="utf-8")
    assert "MNEMOSYNE [A0]</strong>" not in index2 and "MNEMOSYNE [A0]" in index2
    assert "-15.0 VETO" in index2
    assert "-5.0 LEAN_REJECT" in index2
    assert "D15 1339" in index2
    assert "D15=?" not in (out2 / "llms.txt").read_text(encoding="utf-8")
    assert "total_broadcasts=1339" in (out2 / "live.md").read_text(encoding="utf-8")

    st_out = json.loads((out2 / "state.json").read_text(encoding="utf-8"))
    assert st_out["body"]["true_zombie_axioms"] == ["A5"]
    assert st_out["body"]["true_zombie_count"] == 1

    ans_out = json.loads((out2 / "answers.json").read_text(encoding="utf-8"))
    assert ans_out["count"] == 25
    assert ans_out["answers"][0]["schema_version"] == 1
    assert ans_out["answers"][-1]["schema_version"] == 2
    assert ans_out["answers"][-1]["seat_ballots"][0]["stance"] == "VETO"
    assert ans_out["answers"][-1]["seat_ballots"][0]["score"] == -15.0

    # Word-boundary truncation must never slice mid-word and must honor max_len=1
    cut = build_studio_floor._truncate_word_boundary("alpha beta gamma delta", 15)
    assert cut == "alpha beta…"
    assert build_studio_floor._truncate_word_boundary("ab", 1) == "a"

    # 25 full 10-seat v2 answers in answers.jsonl must keep index.html well under 50 KB
    ten_ballots = [{"seat": s, "seat_axiom": ax, "invoked_axiom": ax, "vote": "APPROVE", "weight": 6.0} for s, ax in build_studio_floor.SEAT_PRIMARY_AXIOMS.items()]
    heavy_v2 = [
        {**mixed_answers[-1], "id": f"v2-{i}", "question_id": f"gh-{60+i}-heavy", "seat_ballots": ten_ballots, "answer": "Word " * 120}
        for i in range(25)
    ]
    (fx / "answers.jsonl").write_text("\n".join(json.dumps(r) for r in heavy_v2) + "\n", encoding="utf-8")
    (fx / "state.json").write_text(json.dumps({**state, "freshness": {"body": None}}), encoding="utf-8")
    out_heavy = tmp_path / "_site_heavy_v2"
    heavy_meta = build_studio_floor.build_studio_floor(out_dir=out_heavy, fixture_dir=fx)
    assert heavy_meta["index_bytes"] <= 50_000
    assert json.loads((out_heavy / "answers.json").read_text(encoding="utf-8"))["count"] == 25

    # Missing ballots -> 'unreported', NEVER '10-0'
    (fx / "broadcasts.jsonl").write_text(json.dumps({"broadcast_id": "bare", "governance": {"approval_rate": 0.5}}) + "\n", encoding="utf-8")
    out3 = tmp_path / "_site_unreported"
    build_studio_floor.build_studio_floor(out_dir=out3, fixture_dir=fx)
    cass_bare = json.loads((out3 / "cassettes.json").read_text(encoding="utf-8"))["cassettes"][4]
    assert cass_bare["headcount"] == "unreported"
    assert cass_bare["hollow_gap"] is None
    assert cass_bare["seats"] == {}
    index3 = (out3 / "index.html").read_text(encoding="utf-8")
    assert "Gap unreported" in index3
    assert "Per-seat ballots unreported for this broadcast." in index3

    # Verify JS syntax cleanly on updated template
    js_match = re.findall(r"<script>\s*(.*?)\s*</script>", index2, re.DOTALL)
    assert len(js_match) == 1
    js_path = tmp_path / "floor_v2.js"
    js_path.write_text(js_match[0], encoding="utf-8")
    node_bin = shutil.which("node")
    assert node_bin is not None
    chk = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stderr

    # PR-B3 v2 answer ballot format (`vote`/`weight`, omitted flat headcounts) renders cleanly in Issue receipts
    v2_receipt = deliver_chamber_answers.format_verdict_receipt(
        issue_number=54,
        answer=mixed_answers[-1],
        d15_record=b_820,
    )
    assert "for=`0` against=`2` abstain=`0`" in v2_receipt
    assert "`MNEMOSYNE [A0]`: `VETO` (score=`-15.0`)" in v2_receipt
    assert "`IANUS [A9 invoked A4]`: `LEAN_REJECT` (score=`-5.0`)" in v2_receipt


def test_pr_a5_reject_vs_veto_slots_2_4_5_and_word_boundary_excerpts(tmp_path: Path) -> None:
    from tools import koina

    # Slot 2 (06b7940b3ec3) & Slot 4 (753b6d981694) match verified raw S3 ballots
    slot2 = next(c for c in build_studio_floor.STATIC_CASSETTES if c["slot"] == "2")
    assert slot2["seats"]["IANUS"] == {"axiom": "A9", "stance": "LEAN_APPROVE", "score": 5.0}
    assert slot2["seats"]["MNEMOSYNE"]["score"] == 8.0
    assert slot2["seats"]["TECHNE"]["score"] == 8.0
    assert slot2["seats"]["LOGOS"]["score"] == 5.0

    slot4 = next(c for c in build_studio_floor.STATIC_CASSETTES if c["slot"] == "4")
    assert slot4["headcount"] == "4-0-6"
    assert slot4["hollow_gap"] == -0.15
    assert "6 ABSTENTIONS" in slot4["banner"]
    assert all(s["stance"] != "UNKNOWN_RING2" for s in slot4["seats"].values())
    assert slot4["seats"]["HERMES"] == {"axiom": "A1", "stance": "APPROVE", "score": 5.0}

    # 87fe00b2962b regression: REJECT renders " REJECT", NEVER " VETO"
    seats_html = build_studio_floor._render_seat_strip_html({
        "IANUS": {"axiom": "A9", "invoked_axiom": "A9", "stance": "REJECT", "score": -7.0},
        "MNEMOSYNE": {"axiom": "A0", "invoked_axiom": "A0", "stance": "VETO", "score": -15.0},
        "CHAOS": {"axiom": "A10", "invoked_axiom": "A10", "stance": "LEAN_REJECT", "score": -8.0},
    })
    assert "-7.0 REJECT" in seats_html
    assert "-7.0 VETO" not in seats_html
    assert "-15.0 VETO" in seats_html
    assert "-8.0 LEAN_REJECT" in seats_html

    # Slot 5 prefers broadcast's own axioms_in_tension[0] and body_cycle over live body state
    fx = tmp_path / "fx5"
    fx.mkdir()
    state = _sample_state(body_stale=False)
    state["body"]["cycle"] = 11609
    state["body"]["dominant_axiom"] = "A8"
    state["latest_d15"] = {
        "broadcast_id": "34d7c16c0eff",
        "text_excerpt": (
            "Two independent minds converged without speaking: transparency requires provenance "
            "and explicit renewal clauses across every evolution checkpoint. Humans and AI: stop per"
        ),
    }
    b_own = {
        "broadcast_id": "34d7c16c0eff",
        "timestamp": "2026-12-15T16:03:28Z",
        "body_cycle": 11522,
        "axioms_in_tension": ["A1"],
        "governance": {"verdict": "PROCEED", "approval_rate": 0.15, "parliament_votes": _parl_votes_811()},
    }
    (fx / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (fx / "broadcasts.jsonl").write_text(json.dumps(b_own) + "\n", encoding="utf-8")
    (fx / "answers.jsonl").write_text("", encoding="utf-8")
    out = tmp_path / "_site_a5"
    meta = build_studio_floor.build_studio_floor(out_dir=out, fixture_dir=fx)
    assert meta["index_bytes"] <= 50_000
    cass5 = json.loads((out / "cassettes.json").read_text(encoding="utf-8"))["cassettes"][4]
    assert cass5["body_cycle"] == 11522
    assert cass5["axiom"] == "A1"
    st_out = json.loads((out / "state.json").read_text(encoding="utf-8"))
    assert st_out["latest_d15"]["text_excerpt"].endswith("stop…")

    # koina.norm_broadcast uses word-boundary truncation (<= 160 chars)
    long_rec = {
        "broadcast_id": "b-long",
        "d15_output": "Constitutional governance preserves dissent and explicit abstention " * 5,
    }
    nb = koina.norm_broadcast(long_rec)
    assert len(nb["text_excerpt"]) <= 160
    assert nb["text_excerpt"].endswith("…")
