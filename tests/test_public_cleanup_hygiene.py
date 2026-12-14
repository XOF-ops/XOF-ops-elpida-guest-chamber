"""Regression tests ensuring Guest Chamber public onboarding, workflows, and tools stay clean."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_claude_md_is_visitor_safe_and_preserves_operator_archive() -> None:
    visitor = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    archived = (ROOT / ".claude" / "CHAMBER_OPERATOR_ORIENTATION.md").read_text(encoding="utf-8")

    assert "Visitor Agent Orientation" in visitor
    assert "tools/mirror_mcp.py" in visitor
    assert "tools/koina.py" in visitor
    assert "Do NOT impersonate an internal chamber seat" in visitor
    assert "Append to `.claude/bridge/from_chamber.md`" not in visitor
    assert "KL is προοπτική" in archived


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


def test_keepalive_digest_avoids_captured_at_hash_churn_and_reads_event_type() -> None:
    wf = (ROOT / ".github" / "workflows" / "keepalive-and-outside-in-digest.yml").read_text(encoding="utf-8")
    norm_block = wf.split("normalized = {")[0]
    assert '"body_rhythm": body.get("rhythm")' in norm_block
    assert 'obj.get("event_type")' in norm_block
    assert '"t2_gate_result":' in norm_block
    assert '"captured_at": wd.get("captured_at")' not in norm_block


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
