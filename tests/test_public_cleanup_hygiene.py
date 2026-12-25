"""Regression tests ensuring Guest Chamber public onboarding, workflows, and tools stay clean."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_claude_md_is_visitor_safe_and_preserves_operator_archive() -> None:
    visitor = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    archived = (ROOT / ".claude" / "CHAMBER_OPERATOR_ORIENTATION.md").read_text(encoding="utf-8")

    assert len(visitor.splitlines()) <= 35
    assert "AUTHORIZES_NOTHING: true" in visitor
    assert "/llms.txt" in visitor
    assert "tools/mirror_mcp.py" in visitor
    assert "tools/koina.py" in visitor
    assert "knock-tension.yml" in visitor
    assert "Do NOT impersonate an internal chamber/D16/Fable seat" in visitor
    assert "Append to `.claude/bridge/from_chamber.md`" not in visitor
    assert "KL is προοπτική" in archived or "CHAMBER" in archived.upper()


def test_readme_surfaces_pages_pulse_mcp_cli_and_reachability() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in (
        "https://xof-ops.github.io/XOF-ops-elpida-guest-chamber/",
        "https://xof-ops.github.io/XOF-ops-elpida-guest-chamber/pulse/",
        "tools/mirror_mcp.py",
        "tools/koina.py",
        "pulse/WHAT_A_CITIZEN_CAN_REACH.md",
        "pulse/weather.md",
    ):
        assert needle in readme, needle


def test_pr_target_and_digest_spam_workflows_removed() -> None:
    wf_dir = ROOT / ".github" / "workflows"
    for deleted in (
        "axiom-guard.yml",
        "chamber-heartbeat.yml",
        "citizen-detect.yml",
        "keepalive-and-outside-in-digest.yml",
    ):
        assert not (wf_dir / deleted).exists(), deleted

    for wf_path in sorted(wf_dir.glob("*.yml")):
        text = wf_path.read_text(encoding="utf-8")
        assert "pull_request_target" not in text, wf_path.name

    mirror = (wf_dir / "mirror-pulse.yml").read_text(encoding="utf-8")
    assert "permissions: {}" in mirror
    assert 'FORCE_JAVASCRIPT_ACTIONS_TO_NODE24: "true"' in mirror
    assert "actions/checkout@df4cb1c069e1874edd31b4311f1884172cec0e10" in mirror
    assert "persist-credentials: false" in mirror


def test_docs_scrubbed_for_live_state_json_telemetry() -> None:
    mirror_md = (ROOT / "tools" / "mirror_mcp.md").read_text(encoding="utf-8")
    koina_md = (ROOT / "tools" / "koina.md").read_text(encoding="utf-8")
    assert "freshness.body.stale === false" in mirror_md
    assert "freshness.body.stale === false" in koina_md
    assert "whatever its inner fields say" not in koina_md


def test_weather_script_separates_state_and_d15_thresholds_and_parses() -> None:
    raw_bytes = (ROOT / "tools" / "weather.sh").read_bytes()
    sh = raw_bytes.decode("utf-8")
    assert b"\r\n" not in raw_bytes
    assert "STATE_STALE_THRESHOLD_S=900" in sh
    assert "D15_STALE_THRESHOLD_S=86400" in sh
    assert "freshness.head.status" in sh

    bash_bin = shutil.which("bash")
    if bash_bin:
        proc = subprocess.run([bash_bin, "-n"], input=raw_bytes, capture_output=True)
        assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")


def test_tools_tests_workflow_covers_both_suites() -> None:
    wf = (ROOT / ".github" / "workflows" / "tools-tests.yml").read_text(encoding="utf-8")
    assert "pytest tests/ tools/tests/ -q" in wf
    assert "contents: read" in wf
    assert "persist-credentials: false" in wf
    assert 'FORCE_JAVASCRIPT_ACTIONS_TO_NODE24: "true"' in wf


def test_admit_workflow_uses_digest_pinned_comment_and_checkout_hardening() -> None:
    wf_dir = ROOT / ".github" / "workflows"
    admit = (wf_dir / "chamber-admit-to-s3.yml").read_text(encoding="utf-8")
    assert "issue_comment:" in admit
    assert "contains(github.event.comment.body, '/admit sha256:')" in admit
    assert "github.event.label.name == 'admitted'" not in admit

    for wf_path in sorted(wf_dir.glob("*.yml")):
        if wf_path.name == "diplomat.yml":
            continue
        text = wf_path.read_text(encoding="utf-8")
        if "actions/checkout@" in text:
            assert "persist-credentials: false" in text, wf_path.name
