"""Local evaluation scenarios. Model requests only receive user-visible inputs."""

import asyncio
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.text import TextIndex, chapters, decode
from scripts.eval_agent import CountedModel, check_answer, evaluate, load_story, wait_ready
from scripts.release_matrix import validate_matrix

ROOT = Path(__file__).resolve().parents[1]
HOLDOUT = ROOT / ".cache/phase-b/holdout"


def holdout(folder):
    """Read a sealed reviewer's fixture. Enforce a genuinely earlier, incomplete prefix."""
    story = (folder / "story.txt").read_bytes()
    body = decode(story)
    index = TextIndex(body, chapters(body))
    spec = json.loads((folder / "case.json").read_text(encoding="utf8"))
    question, selection = spec["question"], spec["selection"]
    full, early, evidence = spec["full"], spec["early"], spec["evidence"]
    a, b = selection
    if not (
        isinstance(question, str)
        and 0 < len(question.strip()) <= 200
        and all(type(n) is int for n in (a, b, early, full))
        and 0 <= a < b <= early < full <= len(body)
        and b - a <= 24
        and not any(ch.isspace() for ch in body[a:b])
        and 2 <= len(evidence) <= 3
        and sorted(evidence) == evidence
        and all(type(x) is int and type(y) is int and 0 <= x < y <= full for x, y in evidence)
        and evidence[-2][1] <= early <= evidence[-1][0]
        and len({index.position(x)["chapter"] for x, _ in evidence}) > 1
    ):
        raise ValueError("Expected a two-checkpoint cross-chapter review case")
    for name in ("station", "seed", "silver"):
        if body == decode(load_story(name)[0]):
            raise ValueError("Published development example")
    kinds = spec.get("kinds", ["QUOTE"] * len(evidence))
    if len(kinds) != len(evidence) or not set(kinds) <= {
        "QUOTE",
        "GUESS",
        "SELF_REPORT",
        "REPORTED",
    }:
        raise ValueError("Invalid citation kinds")
    fields = {"question": question, "selection": selection}
    return story, [
        dict(**fields, id="holdout", cursor=full, evidence=evidence, kinds=kinds),
        dict(**fields, id="holdout-rollback", cursor=early, evidence=[]),
    ]


def scenario(version, suite, engine, *, folder=HOLDOUT):
    """Never share app state, jobs or SQLite files across comparison arms."""
    story = holdout(folder) if suite == "holdout" else None
    with TemporaryDirectory() as directory, patch.dict(os.environ, {"ENABLE_INFERENCE": "0"}):
        model = CountedModel() if engine == "sglang" else None
        app = create_app(Path(directory), model=model, samples=False, agent_version=version)
        with TestClient(app) as client:
            result = evaluate(client, model, suite=suite, fixture=story)
            if result["agent_version"] != version:
                raise RuntimeError("Wrong execution version")
            if model:
                result["transport"] = dict(model.responses)
                result["attempts"] = dict(model.attempts)
                result["model_key"] = hashlib.sha256(model.name.encode()).hexdigest()
                # A valid mock can pass protocol tests but cannot qualify a release.
                if not model.responses["Links"]:
                    result["passed"] = False
                for pair in result["pairs"]:
                    for mode in ("direct", "selected"):
                        item = pair[mode]
                        required = {"ToolAction", "TaskPlan"} if version == "v2" else {"Action"}
                        if item["answerable"]:
                            required.update(
                                {"Analysis", "Reflection"} if version == "v2" else {"Answer"}
                            )
                        if not required <= item["responses"].keys():
                            item["passed"] = result["passed"] = False
            # This temporary book has no previous pipeline. Read only after the
            # background completion barrier and check that the original supports the edge.
            # The API owns its own SQLite connection on the ASGI thread.
            uri = (Path(directory) / "reader.sqlite").as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                result["visible_facts"] = db.execute(
                    """SELECT count(*) FROM facts f JOIN books b ON b.id=f.book_id
                       JOIN originals o ON b.id=o.book_id
                       WHERE f.pipeline=? AND f.max_input_end<=b.cursor
                         AND instr(substr(o.body,f.start+1,f.end-f.start),f.subject)>0
                         AND instr(substr(o.body,f.start+1,f.end-f.start),f.object)>0""",
                    (app.state.store.pipeline,),
                ).fetchone()[0]
            return result


def deployment_probe():
    """A readiness probe is never counted as an inference."""

    async def probe():
        model = CountedModel()
        try:
            await model.probe()
            return hashlib.sha256(model.name.encode()).hexdigest() if model.ready else None
        finally:
            await model.close()

    return asyncio.run(probe())


def reader_cycle(version, engine):
    """Exercise auto-chapter, a pending worker, restart, rewind and a new revision."""
    body, cases = load_story("silver")
    first, full, back = cases
    states = []
    with TemporaryDirectory() as directory, patch.dict(os.environ, {"ENABLE_INFERENCE": "0"}):

        def open_app():
            model = CountedModel() if engine == "sglang" else None
            app = create_app(Path(directory), model=model, samples=False, agent_version=version)
            return TestClient(app), model

        def ready(client, model):
            health = wait_ready(client, "/api/health", lambda r: r["model"] or model is None, 15)
            if health["agent_version"] != version or health["external"]:
                raise RuntimeError("Wrong runtime")

        def move(client, book, case, chapter=None):
            old = book["revision"]
            change = (
                {"auto_chapter": chapter}
                if chapter
                else {"cursor": case["cursor"], "confirm": True}
            )
            newer = (
                client.patch(path + "/progress", json={"revision": old, **change})
                .raise_for_status()
                .json()
            )
            if newer["cursor"] != case["cursor"] or newer["revision"] <= old:
                raise RuntimeError("Unexpected read position")
            stale = client.post(path + "/ask", json={"revision": old, "question": case["question"]})
            if stale.status_code != 409 or stale.json().get("code") != "SCOPE_CHANGED":
                raise RuntimeError("Stale request accepted")
            return newer

        def ask(client, model, book, case, phase):
            url = path + "/analysis?revision=" + str(book["revision"])
            if phase != "pending":
                wait_ready(client, url, lambda s: s["total"] == s["done"] > 0, 60)
            state = client.get(url).raise_for_status().json()
            results = [
                check_answer(client, path, book, case, mode, decode(body), model, version)
                for mode in ("direct", "selected")
            ]
            states.append(
                {
                    "phase": phase,
                    "cursor": book["cursor"],
                    "revision": book["revision"],
                    "done": state["done"],
                    "total": state["total"],
                    "entries": results,
                }
            )

        client, model = open_app()
        with client:
            ready(client, model)
            book = (
                client.post("/api/books", files={"file": ("fixture.txt", body)})
                .raise_for_status()
                .json()
            )
            path = "/api/books/" + book["id"]
            # Suspend the consumer only during the unscored pending-index check.
            with patch.object(client.app.state.store, "claim", return_value=None):
                book = move(client, book, first, 1)
                ask(client, model, book, first, "pending")
            ask(client, model, book, first, "early")
            book = move(client, book, full, 2)
            ask(client, model, book, full, "full")
            book = move(client, book, back)
            ask(client, model, book, back, "rollback")
        client, model = open_app()
        with client:
            ready(client, model)
            saved = client.get(path + "/page").raise_for_status().json()["book"]
            if any(saved[k] != book[k] for k in ("cursor", "revision", "view_offset", "id")):
                raise RuntimeError("Reading state changed at restart")
            ask(client, model, saved, back, "restart")
            book = move(client, saved, full, 2)
            ask(client, model, book, full, "reread")
            if (
                client.delete(path).status_code != 204
                or client.get(path + "/page").status_code != 404
            ):
                raise RuntimeError("Deleted book still readable")
        return {
            "states": states,
            "passed": states[0]["done"] < states[0]["total"]
            and all(entry["passed"] for state in states for entry in state["entries"]),
        }


def release(reports_dir, folder=HOLDOUT, *, engine="sglang"):
    """Evaluate gates, never modify reader settings or grant approval automatically."""
    matrix = validate_matrix(reports_dir)
    blockers = list(matrix["blockers"])
    report = {
        "scenario": "release",
        "requested_engine": engine,
        "decision": "hold",
        "matrix": matrix,
        "blockers": blockers,
        "runs": {},
        "model_ready": None,
    }
    if engine == "sglang":
        key = deployment_probe()
        report["model_ready"] = bool(key)
        if not key:
            blockers.append("model_unavailable")
            return report
        if matrix.get("model_key") and matrix["model_key"] != key:
            blockers.append("model_mismatch")
            return report
    else:
        blockers.append("rules_only")
    if not (folder / "case.json").is_file() or not (folder / "story.txt").is_file():
        blockers.append("holdout_unverified")
        suites = ("seed", "station", "silver")
    else:
        suites = ("seed", "station", "silver", "holdout")
    verified_extract = False
    for version in ("legacy", "v2"):
        for suite in (*suites, "lifecycle"):
            name = version + "-" + suite
            try:
                if suite == "lifecycle":
                    result = reader_cycle(version, engine)
                else:
                    result = scenario(version, suite, engine, folder=folder)
                    if engine == "sglang" and result.get("model_key") != key:
                        blockers.append(name + ":model_mismatch")
                        return report
                    if (
                        version == "v2"
                        and result.get("transport", {}).get("Links")
                        and result["visible_facts"]
                    ):
                        verified_extract = True
                report["runs"][name] = result
                if version == "v2" and not result["passed"]:
                    blockers.append(name + ":failed")
            except (
                RuntimeError,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                sqlite3.Error,
                httpx.HTTPError,
            ) as exc:
                blockers.append(name + ":" + type(exc).__name__)
                if isinstance(exc, RuntimeError) and str(exc) in {
                    "Invalid citation",
                    "Expired request accepted",
                    "Source preview crossed the authorized scope",
                    "Wrong book or progress snapshot",
                    "Stale request accepted",
                    "Deleted book still readable",
                    "Source preview differs from the citation",
                    "Question or preview changed the reader position",
                }:
                    return report
    if not verified_extract:
        blockers.append("model_extraction_unverified")
    # Independent offline, human and resource checks are documented separately.
    report["decision"] = "hold" if blockers else "await_maintainer"
    return report
