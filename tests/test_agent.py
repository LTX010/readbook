import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.main import create_app
from backend.reading_agent.contracts import Span
from backend.reading_agent.memory.extract import literal_links
from backend.storage import Store
from backend.text import Problem, Snapshot, TextIndex, chapters, sentences
from tests.agent.workflow import WorkflowStub

DOC = (Path(__file__).parents[1] / "docs/PRD.md").read_text(encoding="utf8")
STORY = DOC.split("```text\n")[1].split("\n```")[0]
PAPER = "信是谁写的？"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    # Explicit offline mode must not construct a model client.
    monkeypatch.setattr("backend.main.Model", lambda: pytest.fail("unexpected model call"))
    with TestClient(create_app(tmp_path, samples=False)) as c:
        yield c


def import_book(c, text=STORY):
    r = c.post("/api/books", files={"file": ("book.txt", text.encode("utf-8-sig"))})
    assert r.status_code == 201, r.text
    return "/api/books/" + r.json()["id"]


def mark(c, p, revision, cursor):
    result = c.patch(
        p + "/progress", json={"revision": revision, "cursor": cursor, "confirm": True}
    )
    assert result.is_success, result.text
    return result.json()["revision"]


def lookup(c, p, revision, start=3, end=4, question=PAPER, op="ask"):
    body = {"revision": revision, "selection": {"start": start, "end": end}}
    if op == "ask":
        body.update(question=question)
    return c.post(p + "/" + op, json=body)


def test_progress_and_evidence(client):
    c = client
    assert not c.get("/api/health").json()["model"]
    p = import_book(c)
    assert lookup(c, p, 0).status_code == 422
    assert c.patch(p + "/progress", json={"revision": 0, "cursor": 9}).status_code == 422
    rev = 0
    for cursor, kinds in [
        (9, []),
        (26, ["GUESS"]),
        (39, ["GUESS", "SELF_REPORT"]),
        (26, ["GUESS"]),
    ]:
        rev = mark(c, p, rev, cursor)
        r = lookup(c, p, rev).json()
        assert r["engine"] == "rules"
        assert r["tools"] == ["check_scope", "search", "verify"]
        assert [v["kind"] for v in r["items"]] == kinds
        assert r["status"] == ("RAW_ONLY" if kinds else "INSUFFICIENT")
        for v in r["items"]:
            assert v["text"] == STORY[v["start"] : v["end"]]
            assert v["end"] <= cursor
        assert lookup(c, p, rev, question="结局是什么？").json()["items"] == []
    assert lookup(c, p, rev - 1).status_code == 409
    assert lookup(c, p, rev, 27, 29).status_code == 422
    assert c.get(p + "/source?revision=4&start=27&end=39").status_code == 422
    excerpt = c.get(p + "/source?revision=4&start=3&end=4").json()
    assert excerpt["left"] + excerpt["text"] + excerpt["right"] == STORY[:26]


def test_tools(client):
    c = client
    p = import_book(c)
    mark(c, p, 0, 39)
    res = lookup(c, p, 1, 27, 29, "上次提到他是什么时候？").json()
    assert res["intent"] == "previous" and res["items"][0]["text"] == STORY[:9]
    assert lookup(c, p, 1, 0, 2, "他跟谁有关系？").json()["items"][0]["text"] == STORY[:9]
    assert lookup(c, p, 1, 0, 2, op="relations").json()["items"][0]["object"] == "苏禾"
    assert lookup(c, p, 1, 0, 2, "第一次出现").json()["items"][0]["start"] == 0
    for s in [
        "陆桥没有帮助苏禾。",
        "陆桥可能把信交给苏禾。",
        "陆桥不曾与苏禾同行。",
        "陆桥和苏禾。",
    ]:
        p = import_book(c, s)
        mark(c, p, 0, len(s))
        assert not lookup(c, p, 1, 0, 2, op="relations").json()["items"]


def test_relation_questions_filter_type_and_direction(client):
    text = "陆桥帮助苏禾。\n陆桥把信交给程远。\n沈舟帮助陆桥。"
    path = import_book(client, text)
    rev = mark(client, path, 0, len(text))

    def ask(question):
        result = lookup(client, path, rev, 0, 2, question).json()
        return [item["text"] for item in result["items"]]

    assert ask("陆桥帮助了谁？") == ["陆桥帮助苏禾。"]
    assert ask("谁是陆桥帮助过的人？") == ["陆桥帮助苏禾。"]
    assert ask("谁是他帮助过的人？") == ["陆桥帮助苏禾。"]
    assert ask("谁被他帮助了？") == ["陆桥帮助苏禾。"]
    assert ask("苏禾被陆桥帮助过吗？") == ["陆桥帮助苏禾。"]
    assert ask("谁帮助了陆桥？") == ["沈舟帮助陆桥。"]
    assert ask("陆桥被谁帮助了？") == ["沈舟帮助陆桥。"]
    assert ask("他被沈舟帮助过吗？") == ["沈舟帮助陆桥。"]
    assert ask("帮助过他的人是谁？") == ["沈舟帮助陆桥。"]
    assert ask("陆桥把信交给谁？") == ["陆桥把信交给程远。"]
    assert ask("谁把信交给陆桥？") == []
    assert ask("陆桥与谁同行？") == []
    assert ask("和谁有关系？") == text.splitlines()


def test_indexed_relation_filtered_before_limit(tmp_path):
    # The matching edge is outside both the nearby text and the latest eight edges.
    text = "陆桥回到港口。\n" + "天色渐暗。\n" * 120 + "陆桥帮助苏禾。\n"
    text += "沈舟帮助陆桥。\n陆桥把信交给程远。\n" * 8
    store = Store(tmp_path, "rules")
    try:
        key = store.add("story.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        agent = ReadingAgent(store)
        selection = Span(0, 2)
        job = store.claim()
        store.finish(job, list(literal_links(text, sentences(text, 0, len(text)))))
        edges = agent.tools(key, 1, selection).relations()
        assert len(edges) == 8 and all(edge["object"] != "苏禾" for edge in edges)
        result = asyncio.run(agent.run(key, 1, selection, "陆桥帮助了谁？"))
        assert [item["text"] for item in result["items"]] == ["陆桥帮助苏禾。"]
    finally:
        store.db.close()


def test_changed_suffix(client):
    prefix = STORY[:26]
    outputs = []
    for end in ["陆桥说：“信是我写的。”", "姐姐是作者。", "不存在。"]:
        p = import_book(client, prefix + end)
        mark(client, p, 0, len(prefix))
        observed = []
        for op in ["ask", "mentions", "relations"]:
            result = lookup(client, p, 1, 0, 2, op=op).json()
            result.pop("book_id")
            observed.append(result)
        outputs.append(observed)
    assert outputs[0] == outputs[1] == outputs[2]


def test_unicode_chapter_and_restart(client):
    c = client
    p = import_book(c, "第一章 开始\r\n🌊陆桥。\r\nChapter 2 远方\n陆桥。")
    page = c.get(p + "/page?chapter=2").json()
    assert page["text"].startswith("Chapter 2")
    assert page["book"]["cursor"] == 0
    mark(c, p, 0, page["book"]["n_chars"])
    m = lookup(c, p, 1, 8, 10, op="mentions").json()
    assert m["term"] == "陆桥" and m["previous"] is None
    assert len(m["hits"]) == 2
    assert c.delete(p).status_code == 204
    assert c.get(p + "/page").status_code == 404


def test_input_errors(client):
    for file in [("e.txt", b" "), ("a.txt", b"\xfe\xff"), ("bad.txt", b"a\x00b"), ("a.exe", b"x")]:
        assert client.post("/api/books", files={"file": file}).status_code == 422
    assert client.get("/api/books").json() == []


@pytest.mark.parametrize("old_cursor,cursor", [(39, 9), (9, 39), (39, 0)])
def test_resume_after_pipeline_switch(tmp_path, old_cursor, cursor):
    store = Store(tmp_path, "rules")
    try:
        key = store.add("story.txt", STORY.encode())["id"]
        store.progress(key, Change(revision=0, cursor=old_cursor, confirm=True))
        store.db.close()
        store = Store(tmp_path, "model")
        store.progress(key, Change(revision=1, cursor=cursor, confirm=True))
        store.db.close()
        store = Store(tmp_path, "rules")
        if cursor:
            job = store.claim()
            assert job[:4] == (key, 2, 0, cursor)
            store.finish(job, [])
        assert store.claim() is None
        count = int(cursor > 0)
        assert store.analysis(key, 2) == {"total": count, "done": count, "failed": 0}
    finally:
        store.db.close()


def test_stale_job_and_resume(tmp_path):
    s = Store(tmp_path, "local")
    key = s.add("b.txt", STORY.encode())["id"]
    s.progress(key, Change(revision=0, cursor=39, confirm=True))
    job = s.claim()
    s.progress(key, Change(revision=1, cursor=9, confirm=True))
    s.finish(job, [("陆桥", "GIVE", "苏禾", 0, 9)])
    assert not s.facts.lookup_scoped(Snapshot(key, 2, 9), "陆桥")
    s.claim()
    s.db.close()
    s = Store(tmp_path, "local")
    assert s.meta(key)["cursor"] == 9
    retry = s.claim()
    s.finish(retry, [("陆桥", "GIVE", "苏禾", 0, 9)])
    assert len(s.facts.lookup_scoped(Snapshot(key, 2, 9), "陆桥")) == 1
    s.delete(key)
    s.finish(retry, [])
    assert not s.db.execute("SELECT * FROM facts").fetchall()
    assert not s.db.execute("SELECT * FROM jobs").fetchall()
    s.db.close()


def test_delayed_tool_response(tmp_path):
    s = Store(tmp_path, "local")
    key = s.add("b.txt", STORY.encode())["id"]
    s.progress(key, Change(revision=0, cursor=39, confirm=True))

    async def delayed(data):
        s.progress(key, Change(revision=1, cursor=9, confirm=True))
        raise TimeoutError

    agent = ReadingAgent(s, WorkflowStub(reflect=delayed))
    with pytest.raises(Problem) as error:
        asyncio.run(agent.run(key, 1, Span(3, 4), PAPER))
    assert error.value.status == 409
    s.db.close()


def test_every_position():
    for cursor in range(4, len(STORY) + 1):
        results = []
        for suffix in ["", "\n陆桥离开了。", "竟然是真的！"]:
            text = STORY[:cursor] + suffix
            scope = TextIndex(text, chapters(text)).prefix(Snapshot("b", 1, cursor))
            results.append((scope.mentions(Span(3, 4)), scope.candidates(Span(3, 4), PAPER)))
        assert results[0] == results[1] == results[2]


def test_cross_book_find_and_revision(client):
    one = import_book(client)
    two = import_book(client, "山路尽头。\n薛明帮助白鹭。")
    mark(client, one, 0, 39)
    mark(client, two, 0, 5)
    for term in ["陆桥", "白鹭"]:
        assert (
            client.post(two + "/find", json={"revision": 1, "term": term}).json()["selection"]
            is None
        )
    assert client.post(one + "/find", json={"revision": 1, "term": "陆桥"}).json()["selection"] == {
        "start": 27,
        "end": 29,
    }
    assert (
        client.patch(
            one + "/progress", json={"revision": 0, "confirm": True, "cursor": 0}
        ).status_code
        == 409
    )
    assert client.get(one + "/page").json()["book"]["cursor"] == 39
    assert client.get(two + "/page").json()["book"]["cursor"] == 5


def test_large_upload_and_readback(client):
    text = ("第一章 开始\n" + ("老陈打开窗户。远处的船只慢慢靠岸。\n" * 280000))[:5000000]
    assert len(text) == 5000000
    p = import_book(client, text)
    page = client.get(p + "/page").json()
    assert len(page["text"]) == 3000 and page["book"]["cursor"] == 0
    assert client.get(p + "/page?start=4999999").json()["end"] == len(text)
    mark(client, p, 0, 5000)
    hits = lookup(client, p, 1, 7, 9, op="mentions").json()
    assert hits["term"] == "老陈" and hits["before"] is not None
    assert all(hit["end"] <= 5000 for hit in hits["hits"])
    next_page = client.post(
        p + "/mentions",
        json={"revision": 1, "selection": {"start": 7, "end": 9}, "before": hits["before"]},
    ).json()
    assert next_page["hits"][0]["start"] < hits["hits"][-1]["start"]
    assert client.delete(p).status_code == 204


def test_denied_untrusted_id(tmp_path):
    s = Store(tmp_path, "rules")
    key = s.add("new.txt", STORY.encode())["id"]
    s.progress(key, Change(revision=0, cursor=26, confirm=True))

    async def invalid(data):
        assert all("信是我写的" not in q for q in data["evidence"].values())
        return SimpleNamespace(items=[SimpleNamespace(id="E99")], status="EVIDENCE")

    agent = ReadingAgent(s, WorkflowStub(reflect=invalid))
    r = asyncio.run(agent.run(key, 1, Span(3, 4), PAPER))
    assert r["status"] == "RAW_ONLY" and all(item["end"] <= 26 for item in r["items"])
    s.db.close()


def test_direct_plot_question_respects_scope(client):
    text = (
        "第一章 邮局\n陆桥把信交给苏禾。\n陆桥把伞交给林安。\n"
        "那是只米色信封。封口处用蓝墨水画了一只燕子。\n第二章 晴天\n苏禾把钥匙交给许伯。"
    )
    path = import_book(client, text)
    end = text.index("第二章")

    def ask(question, revision=1, **extra):
        return client.post(path + "/ask", json=dict(question=question, revision=revision, **extra))

    question = "那封信当时交给了谁？"
    assert ask(question, 0).json()["status"] == "INSUFFICIENT"
    mark(client, path, 0, end)
    for query, expected in [
        (question, "陆桥把信交给苏禾。"),
        ("谁把信交给了苏禾？", "陆桥把信交给苏禾。"),
        ("信封上画了什么？", "那是只米色信封。封口处用蓝墨水画了一只燕子。"),
    ]:
        result = ask(query).json()
        assert result["status"] == "RAW_ONLY"
        assert result["tools"][0] == "check_scope" and result["tools"][-1] == "verify"
        assert "search" in result["tools"] and result["engine"] == "rules"
        assert [q["text"] for q in result["items"]] == [expected]
        item = result["items"][0]
        assert text[item["start"] : item["end"]] == expected and item["end"] <= end
        assert item["line"] == text.count("\n", 0, item["start"]) + 1
    for query in [
        "钥匙交给了谁？",
        "谁把钥匙交给了苏禾？",
        "谁把伞交给了苏禾？",
        "那封信的结局是什么？",
        "前面发生了什么？",
        "信是谁写的？",
    ]:
        assert ask(query, selection=None).json()["status"] == "INSUFFICIENT"
    assert ask("  ").status_code == 422
    assert ask(question, selection={"start": end, "end": end + 1}).status_code == 422
    for op in ["mentions", "relations"]:
        assert client.post(path + "/" + op, json={"revision": 1}).status_code == 422
    mark(client, path, 1, len(text))
    assert "许伯" in ask("钥匙交给了谁？", 2).json()["items"][0]["text"]
    mark(client, path, 2, end)
    assert ask(question, 2).status_code == 409
    assert ask("钥匙交给了谁？", 3).json()["items"] == []


def test_contents_returns_titles_without_changing_scope(client):
    text = "\n　第一章 归来\n甲。\n第2章\n乙。\nChapter 3 Departure\n丙。"
    path = import_book(client, text)
    before = client.get(path + "/page").json()["book"]
    assert client.get(path + "/contents").json() == {"titles": ["归来", "", "Departure"]}
    assert client.get(path + "/page").json()["book"] == before
    assert client.post(path + "/find", json={"term": "Departure", "revision": 0}).json() == {
        "selection": None
    }
    plain = import_book(client, "海" * 5300)
    assert client.get(plain + "/contents").json() == {"titles": ["", "", ""]}
    assert client.delete(path).status_code == 204
    assert client.get(path + "/contents").status_code == 404
