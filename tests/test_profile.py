"""Profile, portrait provider and progress-boundary integration tests."""

import asyncio
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.portrait import configured_service
from backend.storage import GUIDE

PIXEL = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
BODY = (
    "第一章 相逢\n医师林安左眉有一道浅疤，穿青色长衫。\n医师林安说：“我留下。”\n"
    "医师林安救下阿兰。\n木匠林安背着一把刨子。\n木匠林安打开木门。\n林安捡起一根木棍。\n"
)
SECRET = "第二章 隐情\n医师林安手持长剑。\n"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("ENABLE_INFERENCE", "PORTRAIT_MODEL", "PORTRAIT_BASE_URL", "PORTRAIT_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def images(monkeypatch):
    requests = []
    monkeypatch.setenv("PORTRAIT_BASE_URL", "https://images.example.test/v1")
    monkeypatch.setenv("PORTRAIT_MODEL", "test-image")
    monkeypatch.setenv("PORTRAIT_API_KEY", "test-token")

    async def handle(self, request):
        assert str(request.url) == "https://images.example.test/v1/images/generations"
        assert request.headers["authorization"] == "Bearer test-token"
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"b64_json": PIXEL}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return requests


def portrait_count(directory):
    with closing(sqlite3.connect(directory / "reader.sqlite")) as db:
        return db.execute("SELECT COUNT(*) FROM portraits").fetchone()[0]


def prepare(c, text, cursor, name="林安"):
    key = c.post("/api/books", files={"file": ("只在本机.txt", text.encode())}).json()["id"]
    path = "/api/books/" + key
    move(c, path, 0, cursor)
    start = text.index(name)
    return path, {"revision": 1, "selection": {"start": start, "end": start + len(name)}}


def move(c, path, revision, end):
    c.patch(
        path + "/progress", json={"revision": revision, "confirm": True, "cursor": end}
    ).raise_for_status()


def get(c, path, data):
    response = c.post(path + "/profile", json=data)
    response.raise_for_status()
    return response.json()


def draw(c, path, data, service="external"):
    return c.post(path + "/profile/portrait", json={**data, "service": service})


def values(items):
    return [item["value"] for item in items]


def test_namesakes_and_private_prompt(tmp_path, images):
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = prepare(c, BODY + SECRET, len(BODY))
        card = get(c, path, data)
        assert values(card["choices"]) == ["医师", "木匠"]
        assert not card["identity"] and not card["appearance"] and not card["highlights"]
        assert draw(c, path, data).status_code == 422
        assert c.post(path + "/profile", json={**data, "candidate": 777}).status_code == 422
        doctor = {**data, "candidate": card["choices"][0]["source"]["start"]}
        carpenter = {**data, "candidate": card["choices"][1]["source"]["start"]}
        a = get(c, path, doctor)
        assert values(a["identity"]) == ["林安", "医师"]
        assert values(a["appearance"]) == ["左眉有一道浅疤", "穿青色长衫"]
        assert [x["kind"] for x in a["highlights"]] == ["对白", "行动"]
        assert values(get(c, path, carpenter)["appearance"]) == ["背着一把刨子"]
        assert images == []
        for item in a["identity"] + a["appearance"] + a["highlights"]:
            quote = item["source"]
            assert 0 <= quote["start"] < quote["end"] <= len(BODY)
            assert quote["text"] == BODY[quote["start"] : quote["end"]]
            assert quote["chapter"] == 1 and quote["paragraph"] > 1
        assert draw(c, path, doctor, "local").status_code == 422
        assert draw(c, path, {**doctor, "prompt": "客户端描述"}).status_code == 422
        result = draw(c, path, doctor).json()
        assert result["image"] == "data:image/png;base64," + PIXEL
        assert get(c, path, carpenter)["image"] is None
        assert draw(c, path, doctor).json()["image"] == result["image"]
        assert len(images) == 1
        prompt = images[0]["prompt"]
        assert "左眉有一道浅疤" in prompt and "青色长衫" in prompt
        assert all(
            x not in prompt for x in ("林安", "医师", "只在本机", "长剑", "刨子", "隐情", "阿兰")
        )
        assert all("test-token" not in str(x) for x in (result, images))
        assert c.delete(path).is_success
        assert portrait_count(tmp_path) == 0


def test_guide_alias_rollback_and_no_appearance(tmp_path, images):
    text = GUIDE.read_text()
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = prepare(c, text, text.index("第二章"), "萧薰儿")
        first = get(c, path, data)
        assert any("一同离开测验场" in h["source"]["text"] for h in first["highlights"])
        assert not first["appearance"]
        assert draw(c, path, data).json()["code"] == "NO_APPEARANCE"
        assert not images
        pos = text.index("云芝")
        data["selection"] = {"start": pos, "end": pos + 2}
        assert c.post(path + "/profile", json=data).status_code == 422
        for rev, end, revealed in [
            (2, "第十一章", False),
            (3, "第十八章", True),
            (4, "第十一章", False),
        ]:
            move(c, path, rev - 1, text.index(end))
            assert c.post(path + "/profile", json=data).status_code == 409
            data["revision"] = rev
            assert ("云韵" in values(get(c, path, data)["identity"])) == revealed


def test_attribution_claims_duplicates_and_incomplete_text(tmp_path):
    text = (
        "林安自称是医师。林安是青云门的弟子。林安的化名为阿林。\n"
        "林安看见白露身穿红衣。听说林安身穿青色长衫。\n"
        "林安救下阿玉。林安救下阿玉。白露说：“林安是将军。”\n"
        "林安决定留下。林安说：“我去。”林安打开木门。林安手持长剑"
    )
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = prepare(c, text, len(text))
        card = get(c, path, data)
        assert [(x["kind"], x["value"]) for x in card["identity"]] == [
            ("姓名", "林安"),
            ("自称", "医师"),
            ("身份", "弟子"),
            ("所属", "青云门"),
            ("别名", "阿林"),
        ]
        assert card["service"] == "disabled" and not card["appearance"]
        quotes = [x["source"]["text"] for x in card["highlights"]]
        assert quotes == ["林安救下阿玉。", "林安决定留下。", "林安说：“我去。”"]


def test_cache_persists_and_rechecks_visual_evidence(tmp_path, images):
    begin = "林安身穿蓝色长袍。"
    middle = begin + "林安帮助小李。"
    whole = middle + "林安手持折扇。"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = prepare(c, whole, len(begin))
        assert draw(c, path, data).is_success
    with TestClient(create_app(tmp_path, samples=False)) as c:
        assert get(c, path, data)["image"]
        move(c, path, 1, len(middle))
        assert draw(c, path, {**data, "revision": 2}).is_success
        assert len(images) == 1
        move(c, path, 2, len(whole))
        assert not get(c, path, {**data, "revision": 3})["image"]
        assert draw(c, path, {**data, "revision": 3}).is_success
        assert len(images) == 2 and "折扇" in images[1]["prompt"]
        move(c, path, 3, len(begin))
        assert not get(c, path, {**data, "revision": 4})["image"]
        assert portrait_count(tmp_path) == 0


def test_unread_suffix_does_not_affect_card_or_prompt(tmp_path, images):
    prefix = "第一章 青山\n🌊\n林安穿青色长衫。林安说：“我会回来。”\n"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        results = []
        for suffix in ("第二章 身份\n林安是木匠。", "第三章 宝藏\n林安穿红衣。"):
            path, data = prepare(c, prefix + suffix, len(prefix))
            result = draw(c, path, data).json()
            assert result.pop("book_id")
            results.append(result)
        assert results[0] == results[1] and len(images) == 2 and images[0] == images[1]


@pytest.mark.parametrize("delete", [True, False])
def test_late_generation_never_repopulates_a_stale_cache(tmp_path, monkeypatch, delete):
    began, release = threading.Event(), threading.Event()

    class Slow:
        mode = "external"

        async def generate(self, prompt):
            began.set()
            await asyncio.to_thread(release.wait, 5)
            return "data:image/png;base64," + PIXEL

    monkeypatch.setattr("backend.main.configured_service", Slow)
    with TestClient(create_app(tmp_path, samples=False)) as c, ThreadPoolExecutor(1) as executor:
        text = "林安左眉有一道浅疤。"
        path, data = prepare(c, text, len(text))
        pending = executor.submit(draw, c, path, data)
        try:
            assert began.wait(3)
            if delete:
                assert c.delete(path).is_success
            else:
                move(c, path, 1, 0)
        finally:
            release.set()
        assert pending.result().status_code == (404 if delete else 409)
        assert portrait_count(tmp_path) == 0


def test_missing_service_or_invalid_image_does_not_break_text(tmp_path, monkeypatch):
    text = "医师林安穿青衣。林安救下小吉。"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = prepare(c, text, len(text))
        assert draw(c, path, data, "disabled").json()["code"] == "PORTRAIT_DISABLED"
    monkeypatch.setenv("PORTRAIT_BASE_URL", "http://127.0.0.1:5566/v1")
    monkeypatch.setenv("PORTRAIT_MODEL", "test")

    async def bad_response(self, request):
        return httpx.Response(200, json={"data": [{"url": "https://example.org/no-fetch"}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", bad_response)
    with TestClient(create_app(tmp_path, samples=False)) as c:
        assert draw(c, path, data, "local").json()["code"] == "PORTRAIT_FAILED"
        assert get(c, path, data)["highlights"]
    monkeypatch.setenv("PORTRAIT_BASE_URL", "http://remote.example/v1")
    assert configured_service() is None


def test_qualified_roles_and_an_unqualified_namesake(tmp_path):
    text = "青云门医师林安穿青色长衫。医师林安救下阿玉。林安说：“请进。”\n青山门医师林安穿红衣。"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = prepare(c, text, text.index("青山门"))
        person = get(c, path, data)
        assert not person["choices"]
        assert values(person["identity"]) == ["林安", "医师", "青云门"]
        assert len(person["highlights"]) == 2
        move(c, path, 1, len(text))
        data["revision"] = 2
        assert values(get(c, path, data)["choices"]) == ["青云门医师", "青山门医师"]
        qualified = get(c, path, {**data, "candidate": 0})
        assert values(qualified["appearance"]) == ["穿青色长衫"]
        assert not qualified["highlights"]


def test_portrait_concurrent_requests_share_one_generation(tmp_path, monkeypatch):
    class Pictures:
        mode = "local"
        calls = 0

        async def generate(self, prompt):
            self.calls += 1
            await asyncio.sleep(0.05)
            return "data:image/png;base64," + PIXEL

    service = Pictures()
    monkeypatch.setattr("backend.main.configured_service", lambda: service)
    with TestClient(create_app(tmp_path, samples=False)) as c, ThreadPoolExecutor(2) as pool:
        text = "林安左眉有一道浅疤。"
        path, data = prepare(c, text, len(text))
        tasks = [pool.submit(draw, c, path, data, "local") for _ in range(2)]
        assert all(t.result().json()["image"].endswith(PIXEL) for t in tasks)
        assert service.calls == 1
