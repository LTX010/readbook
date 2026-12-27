"""Explicit real local protocol acceptance. Never read a user's library."""

import json
import os

import pytest

from backend.agent import configured_version
from scripts.release_scenarios import HOLDOUT, deployment_probe, scenario

pytestmark = pytest.mark.skipif(
    os.getenv("ENABLE_INFERENCE") != "1", reason="Explicit local SGLang acceptance only"
)


@pytest.mark.parametrize("suite", ["seed", "holdout"])
def test_two_entry_real_model(suite):
    if suite == "holdout" and not all((HOLDOUT / n).is_file() for n in ("story.txt", "case.json")):
        pytest.skip("No independent review sample. Unverified.")
    if not deployment_probe():
        pytest.skip("Local SGLang unavailable. Unverified.")
    version = configured_version()
    report = scenario(version, suite, "sglang")
    print(json.dumps(report, ensure_ascii=False))
    assert report["agent_version"] == version and report["transport"]["Links"] > 0
    assert [row["cursor"] for row in report["pairs"]] == sorted(
        (row["cursor"] for row in report["pairs"]), reverse=True
    )
    # The original protocol is a control. Its errors stay in the report.
    if version == "v2":
        assert report["passed"]
