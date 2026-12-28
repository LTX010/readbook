"""Public /ask contract for direct questions and highlighted text."""

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app

FIRST = "许安把笔借给江兰。"
UNREAD = "\n第二章 灯下\n江兰把笔交给林越。"
QUESTION = "许安把笔借给谁？"
SELECTED = {"selection": {"start": 0, "end": 2}}
QUOTE = {"start": 0, "end": 9, "text": FIRST, "line": 1, "kind": "QUOTE"}
RELATIONS = {"tool": "relations", "source": "", "ids": ["E1"]}
PENDING = {"tool": "memory", "source": "", "ids": []}
SEARCH_HIT = {"tool": "search", "source": "", "ids": ["E1"]}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from backend.storage import Store

    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    # Keep the pending-index path deterministic despite the asynchronous worker.
    monkeypatch.setattr(Store, "events_ready", lambda self, scope: False)
    with TestClient(create_app(tmp_path, samples=False)) as client:
        yield client


class Book:
    """Keep the expected LF-normalized prefix independent of server offsets."""

    def __init__(self, client, prefix=FIRST):
        self.client = client
        self.prefix = prefix
        raw = (prefix + UNREAD).replace("\n", "\r\n").encode("utf-8-sig")
        upload = client.post("/api/books", files={"file": ("story.txt", raw)})
        assert upload.status_code == 201
        book = upload.json()
        assert book["cursor"] == book["revision"] == 0
        self.path = "/api/books/" + book["id"]
        marked = client.patch(
            self.path + "/progress",
            json={"revision": book["revision"], "cursor": len(prefix), "confirm": True},
        )
        assert marked.status_code == 200 and marked.json()["cursor"] == len(prefix)
        self.revision = marked.json()["revision"]
        self.scope = {"book_id": book["id"], "revision": self.revision, "cursor": len(prefix)}

    def post(self, **fields):
        body = {"revision": self.revision, "question": QUESTION, **fields}
        return self.client.post(self.path + "/ask", json=body)

    def ask(self, **fields):
        response = self.post(**fields)
        assert response.status_code == 200, response.text
        result = response.json()
        assert "林越" not in str(result)
        assert set(result) == self.scope.keys() | {
            "intent",
            "engine",
            "status",
            "items",
            "tools",
            "steps",
            "fallback",
        }
        assert {k: result[k] for k in self.scope} == self.scope
        seen = set()
        for step in result["steps"]:
            assert set(step) == {"tool", "source", "ids"}
            assert step["source"] == "" or step["source"] in seen
            seen.update(step["ids"])
        self.check_citations(result["items"])
        current = self.client.get(self.path + "/page").json()["book"]
        assert (current["revision"], current["cursor"]) == (self.revision, len(self.prefix))
        return result

    def check_citations(self, items):
        spans = [(item["start"], item["end"]) for item in items]
        assert len(spans) <= 3 and spans == sorted(set(spans))
        for item in items:
            assert item.keys() == QUOTE.keys()
            assert item["kind"] in {"QUOTE", "GUESS", "REPORTED", "SELF_REPORT"}
            start, end = item["start"], item["end"]
            assert 0 <= start < end <= len(self.prefix)
            assert item["text"] == self.prefix[start:end]
            assert item["line"] == self.prefix.count("\n", 0, start) + 1
            params = {"revision": self.revision, "start": start, "end": end}
            response = self.client.get(self.path + "/source", params=params)
            assert response.status_code == 200
            source = response.json()
            assert "林越" not in str(source)
            assert {k: source[k] for k in self.scope} == self.scope
            for field in ("start", "end", "text", "line"):
                assert source[field] == item[field]
            # Every test prefix fits inside the source context window.
            assert source["left"] + source["text"] + source["right"] == self.prefix


@pytest.fixture
def book(client):
    return Book(client)


@pytest.fixture
def model(client):
    # Only the foreground agent gets the adapter. No monitor or model extraction runs.
    adapter = SimpleNamespace(
        ready=True,
        understand=AsyncMock(
            return_value={"intent": "relations", "anchor": "许安", "goals": ["借笔对象"]}
        ),
        analyze=AsyncMock(return_value={"support": [["E1"]]}),
        act=AsyncMock(return_value={"tool": "search"}),
        reflect=AsyncMock(
            return_value={"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]}
        ),
    )
    assert client.app.state.agent.version == "v2"
    client.app.state.agent.model = adapter
    return adapter


def assert_scoped_workflow(model):
    for stage in (model.understand, model.act, model.analyze, model.reflect):
        stage.assert_awaited_once()
        assert "林越" not in str(stage.await_args.args[0])
    assert model.reflect.await_args.args[0]["evidence"] == {"E1": FIRST}


@pytest.fixture(params=[{}, {"selection": None}, SELECTED], ids=["direct", "null", "selected"])
def entry(request):
    return request.param


def test_rules_contract(book, entry):
    assert book.ask(**entry) == {
        **book.scope,
        "intent": "search",
        "engine": "rules",
        "status": "RAW_ONLY",
        "items": [QUOTE],
        "tools": ["check_scope", "memory", "search", "verify"],
        "steps": [PENDING, SEARCH_HIT],
        "fallback": None,
    }


def test_followup_uses_prior_evidence(client):
    prefix = FIRST + "\n江兰把笔转交给白宁。"
    result = Book(client, prefix).ask(question="许安把笔借给谁，对方又转交给谁？")
    assert result["steps"] == [RELATIONS, {"tool": "relations", "source": "E1", "ids": ["E2"]}]
    assert [item["text"] for item in result["items"]] == prefix.splitlines()


def test_quotes_keep_original_order_and_tone_without_repeats(client):
    lines = ["许安说：“我猜窗外下雨了。”", "许安说：“听说船还没到。”", "许安说：“我是值班员。”"]
    book = Book(client, "\n".join([*lines, lines[1]]))
    items = book.ask(question="许安说过什么？", **SELECTED)["items"]
    assert [item["text"] for item in items] == lines
    assert [item["kind"] for item in items] == ["GUESS", "REPORTED", "SELF_REPORT"]


def test_model_evidence_and_inputs_stay_inside_scope(book, model, entry):
    result = book.ask(**entry)
    assert (result["engine"], result["status"], result["fallback"]) == ("model", "EVIDENCE", None)
    assert result["items"] == [QUOTE]
    assert result["tools"] == [
        "check_scope",
        "understand",
        "plan",
        "search",
        "analyze",
        "reflect",
        "select",
        "verify",
    ]
    assert result["steps"] == [{"tool": "search", "source": "", "ids": ["E1"]}]
    assert_scoped_workflow(model)


def test_incomplete_adapter_restarts_in_rules_without_dispatch(book, entry):
    adapter = SimpleNamespace(ready=True, understand=AsyncMock())
    book.client.app.state.agent.model = adapter
    result = book.ask(**entry)
    adapter.understand.assert_not_called()
    assert result["engine"] == "rules" and result["fallback"] == "invalid_response"
    assert result["status"] == "RAW_ONLY" and result["items"] == [QUOTE]
    assert result["tools"].count("fallback") == 1


def test_unread_answer_has_no_evidence(book):
    result = book.ask(question="江兰把笔交给谁？")
    assert (result["engine"], result["status"], result["items"]) == ("rules", "INSUFFICIENT", [])
    assert result["steps"] == [PENDING, {"tool": "search", "source": "", "ids": []}]
    params = {"revision": book.revision, "start": 0, "end": len(FIRST) + 1}
    assert_error(book.client.get(book.path + "/source", params=params), 422, "INVALID_RANGE")


def test_abstain_skips_ready_model(book, model, entry):
    result = book.ask(question="许安的结局是什么？", **entry)
    assert result["intent"] == "abstain" and result["steps"] == []
    assert result["engine"] == "rules" and result["fallback"] is None
    assert result["status"] == "INSUFFICIENT" and result["items"] == []
    for stage in (model.understand, model.act, model.analyze, model.reflect):
        stage.assert_not_called()


def test_explicit_model_refusal_does_not_fall_back(book, model, entry):
    model.reflect.return_value = {"status": "INSUFFICIENT", "items": []}
    result = book.ask(**entry)
    assert_scoped_workflow(model)
    assert result["engine"] == "model" and result["fallback"] is None
    assert result["status"] == "INSUFFICIENT" and result["items"] == []


def test_duplicate_selection_restarts_rules_without_exposing_model_ids(book, model, entry):
    model.reflect.return_value["items"] *= 2
    result = book.ask(**entry)
    assert_scoped_workflow(model)
    assert result["fallback"] == "invalid_selection"
    assert (result["engine"], result["status"]) == ("rules", "RAW_ONLY")
    assert result["steps"] == [PENDING, SEARCH_HIT] and result["items"] == [QUOTE]
    assert result["tools"][-5:] == ["select", "fallback", "memory", "search", "verify"]


def test_timeout_restarts_rule_steps_but_keeps_tool_history(book, model, entry):
    model.reflect.side_effect = TimeoutError
    result = book.ask(**entry)
    assert_scoped_workflow(model)
    assert result["fallback"] == "timeout"
    assert result["engine"] == "rules" and result["status"] == "RAW_ONLY"
    assert result["steps"] == [PENDING, SEARCH_HIT] and result["items"] == [QUOTE]
    assert result["tools"] == [
        "check_scope",
        "understand",
        "plan",
        "search",
        "analyze",
        "reflect",
        "fallback",
        "memory",
        "search",
        "verify",
    ]


def assert_error(response, status, code):
    assert response.status_code == status
    assert response.json() == {"code": code}


@pytest.mark.parametrize(
    "fields, field, error",
    [
        ({"question": ""}, "question", "string_too_short"),
        ({"question": "谁" * 201}, "question", "string_too_long"),
        ({"question": 1}, "question", "string_type"),
        ({}, "revision", "missing"),
        ({"revision": "1"}, "revision", "int_type"),
        ({"selection": {"start": False, "end": 2}}, "selection.start", "int_type"),
        ({"cursor": 9}, "cursor", "extra_forbidden"),
    ],
)
def test_schema_validation_returns_detail(book, fields, field, error):
    body = {"revision": book.revision, "question": QUESTION, **fields}
    if error == "missing":
        del body[field]
    response = book.client.post(book.path + "/ask", json=body)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert any(e["loc"] == ["body", *field.split(".")] and e["type"] == error for e in detail)


@pytest.mark.parametrize("length", [1, 200])
def test_question_length_limits_are_inclusive(book, length):
    book.ask(question="谁" * length)


@pytest.mark.parametrize(
    "fields",
    [
        {"question": " \t　"},
        {"selection": {"start": -1, "end": 2}},
        {"selection": {"start": 2, "end": 2}},
        {"selection": {"start": 2, "end": 1}},
        {"selection": {"start": 8, "end": 10}},
        {"selection": {"start": 17, "end": 19}},
    ],
)
def test_range_validation_returns_code(book, fields):
    assert_error(book.post(**fields), 422, "INVALID_RANGE")


def test_selection_limit_and_offsets_use_normalized_code_points(client):
    head = "🌙𠮷记\n"
    term = "𠮷🌊" * 12
    book = Book(client, head + term + "。")
    result = book.ask(question="第一次出现", selection={"start": 4, "end": 28})
    assert [(item["line"], item["text"]) for item in result["items"]] == [(2, term + "。")]
    assert_error(book.post(selection={"start": 4, "end": 29}), 422, "INVALID_RANGE")
    assert_error(book.post(selection={"start": 2, "end": 5}), 422, "INVALID_RANGE")


def test_old_revision_and_deleted_book(book):
    assert_error(book.post(revision=book.revision - 1), 409, "SCOPE_CHANGED")
    assert book.client.delete(book.path).status_code == 204
    assert_error(book.post(**SELECTED), 404, "BOOK_NOT_FOUND")


def test_rewind_during_model_selection_rejects_late_answer(book, model, entry):
    async def rewind(payload):
        response = await asyncio.to_thread(
            book.client.patch,
            book.path + "/progress",
            json={"revision": book.revision, "cursor": 0, "confirm": True},
        )
        assert response.status_code == 200 and response.json()["cursor"] == 0
        return model.reflect.return_value

    model.reflect.side_effect = rewind
    assert_error(book.post(**entry), 409, "SCOPE_CHANGED")
    assert_scoped_workflow(model)


def test_storage_failure(book, monkeypatch):
    unavailable = Mock(side_effect=sqlite3.OperationalError("database unavailable"))
    monkeypatch.setattr(book.client.app.state.store, "visible", unavailable)
    assert_error(book.post(), 503, "STORAGE_UNAVAILABLE")
