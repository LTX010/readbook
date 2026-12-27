"""Opt-in replay. Emit only field scores, IDs, elapsed time and the local model ID."""

import json
import os
import time
from math import ceil

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.reading_agent.llm.sglang import Model
from backend.reading_agent.tasks.profile import ProfileSelection

pytestmark = pytest.mark.skipif(
    os.getenv("AGENT_VERSION") != "v2" or os.getenv("ENABLE_INFERENCE") != "1",
    reason="Unverified without explicit V2 and local inference",
)


class ObservedModel(Model):
    async def request(self, schema, prompt, data, tokens):
        if schema is not ProfileSelection:
            return await super().request(schema, prompt, data, tokens)
        self.eligible = data["eligible"]
        answer = await super().request(schema, prompt, data, tokens)
        self.selected = answer.model_dump()
        return answer


def test_local_profile_replay(tmp_path):
    story = (
        "医师林安左眉有一道浅疤，穿青色长衫。\n医师林安说：“我留下。”\n医师林安救下阿兰。\n"
        "木匠林安背着一把刨子。\n木匠林安打开木门。"
    )
    alias = "阿宁穿蓝色长袍。\n林安救下阿兰。\n林安的别名是阿宁。"
    new = "捕快迟音戴着斗笠。\n捕快迟音扶起阿辰。"
    model = ObservedModel()
    rows = []
    with TestClient(create_app(tmp_path, model, samples=False)) as c:
        for _ in range(80):
            if model.ready is not None:
                break
            time.sleep(0.025)
        if not model.ready:
            pytest.skip("Local SGLang model unavailable, unverified")
        for text, start, candidate, identity, features, actions in [
            (story, 2, 0, ["医师"], ["左眉有一道浅疤", "穿青色长衫"], [19, 32]),
            (story, 2, 42, ["木匠"], ["背着一把刨子"], [54]),
            (alias, 9, None, ["阿宁"], ["穿蓝色长袍"], [9]),
            (new, 2, None, ["捕快"], ["戴着斗笠"], [new.index("\n") + 1]),
        ]:
            key = c.post("/api/books", files={"file": ("练习.txt", text.encode())}).json()["id"]
            path = "/api/books/" + key
            c.patch(
                path + "/progress", json={"revision": 0, "cursor": len(text), "confirm": True}
            ).raise_for_status()
            model.eligible = model.selected = None
            before = time.monotonic()
            result = (
                c.post(
                    path + "/profile",
                    json={
                        "revision": 1,
                        "candidate": candidate,
                        "selection": {"start": start, "end": start + 2},
                    },
                )
                .raise_for_status()
                .json()
            )
            observed = {
                "identity": [i["value"] for i in result["identity"] if i["kind"] != "姓名"],
                "appearance": [i["value"] for i in result["appearance"]],
                "highlights": [i["source"]["start"] for i in result["highlights"]],
            }
            expected = {"identity": identity, "appearance": features, "highlights": actions}
            rows.append(
                {
                    "elapsed_ms": round((time.monotonic() - before) * 1000),
                    "eligible": model.eligible,
                    "selected": model.selected,
                    "fallback": result["fallback"],
                    "model_used": result["engine"] == "model" and model.selected is not None,
                    "correct": {k: observed[k] == v for k, v in expected.items()},
                    "omissions": {k: len(set(v) - set(observed[k])) for k, v in expected.items()},
                    "wrong_attribution": sum(
                        len(set(observed[k]) - set(v)) for k, v in expected.items()
                    ),
                    "false_refusal": not any(observed.values()),
                }
            )
    print(
        json.dumps(
            {
                "model": model.name,
                "rows": rows,
                "p95_ms": sorted(r["elapsed_ms"] for r in rows)[ceil(0.95 * len(rows)) - 1],
                "fallback_rate": sum(bool(r["fallback"]) for r in rows) / len(rows),
            },
            ensure_ascii=False,
        )
    )
    assert all(r["model_used"] and all(r["correct"].values()) for r in rows)
