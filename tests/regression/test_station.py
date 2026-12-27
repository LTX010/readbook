"""Reader-facing behavior across both entry points and a progress rollback."""

from fastapi.testclient import TestClient

from backend.main import create_app
from scripts.eval_agent import evaluate


def test_station_pairs(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    with TestClient(create_app(tmp_path, samples=False)) as client:
        result = evaluate(client)
    assert result["model_calls"] == {}
    assert result["passed"], result
    assert [pair["id"] for pair in result["pairs"]] == [
        "early",
        "complete",
        "paraphrase",
        "wrong-item",
        "rollback",
    ]
    assert all(pair["same_spans"] for pair in result["pairs"])
