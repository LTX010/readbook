"""Explicit real local protocol acceptance. Never read a user's library."""

import json
import os

import pytest

from backend.agent import ReadingAgent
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
    report = scenario(suite, "sglang")
    print(json.dumps(report, ensure_ascii=False))
    assert report["agent_version"] == ReadingAgent.version and report["transport"]["Links"] > 0
    assert [row["cursor"] for row in report["pairs"]] == sorted(
        (row["cursor"] for row in report["pairs"]), reverse=True
    )
    assert report["passed"]
