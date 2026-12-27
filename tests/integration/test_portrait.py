"""Only an explicit click on a current, reviewed card can render an illustration."""

import asyncio
import base64
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
STORY = "医师符雪左眉有一道浅疤，穿青色长衫。\n医师符雪救下阿玉。\n木匠符雪背着一把刨子。"
ALIAS = "阿宁穿蓝色长袍。\n林安救下阿兰。\n林安的别名是阿宁。"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")


class Local:
    version = "local/fixture/1"

    def __init__(self, raw=PNG):
        self.calls = []
        self.raw = raw

    async def render(self, features):
        self.calls.append(features)
        return self.raw


def client(tmp_path, provider=None):
    return TestClient(create_app(tmp_path, samples=False, portrait_provider=provider))


def prepare(c, text=STORY, start=2, cursor=None):
    key = c.post("/api/books", files={"file": ("书名保密.txt", text.encode())}).json()["id"]
    path = "/api/books/" + key
    move(c, path, 0, cursor or len(text))
    return path, {"selection": {"start": start, "end": start + 2}, "revision": 1}


def move(c, path, rev, end):
    c.patch(
        path + "/progress", json={"revision": rev, "cursor": end, "confirm": True}
    ).raise_for_status()


def card(c, path, data):
    return c.post(path + "/profile", json=data).raise_for_status().json()


def draw(c, path, data, ref):
    return c.post(path + "/profile/portrait", json=dict(service="local", profile_ref=ref, **data))


def count(tmp_path):
    with closing(sqlite3.connect(tmp_path / "reader.sqlite")) as db:
        return db.execute("SELECT count(*) FROM portrait_cache_v1").fetchone()[0]


def test_ref_config_and_prompt_isolation(tmp_path):
    provider = Local()
    with client(tmp_path, provider) as c:
        path, data = prepare(c)
        assert not card(c, path, data)["profile_ref"]
        doctor = {**data, "candidate": 0}
        carpenter = {**data, "candidate": STORY.index("木匠")}
        ref = card(c, path, doctor)["profile_ref"]
        other, _ = prepare(c)
        for bad_path, bad_data in [
            (other, doctor),
            (path, carpenter),
            (path, {**doctor, "selection": {"start": 0, "end": 2}}),
        ]:
            assert draw(c, bad_path, bad_data, ref).json()["code"] == "PROFILE_EXPIRED"
        assert (
            c.post(path + "/profile/portrait", json={**doctor, "service": "local"}).json()["code"]
            == "PROFILE_EXPIRED"
        )
        for extra in [
            {"prompt": "任意描述"},
            {"url": "http://example.invalid"},
            {"service": "external"},
        ]:
            assert (
                c.post(
                    path + "/profile/portrait",
                    json={**doctor, "profile_ref": ref, "service": "local", **extra},
                ).status_code
                == 422
            )
        assert provider.calls == []
        result = draw(c, path, doctor, ref).raise_for_status().json()
        assert result["image"].startswith("data:image/png;base64,")
        assert (
            draw(c, path, doctor, ref).json() == result
            and card(c, path, doctor)["image"] == result["image"]
        )
        assert not card(c, path, carpenter)["image"] and not card(c, other, doctor)["image"]
        assert provider.calls == [("左眉有一道浅疤", "穿青色长衫")]
        provider.version = "local/fixture/2"
        assert not card(c, path, doctor)["image"]
        assert draw(c, path, doctor, ref).json()["code"] == "PORTRAIT_CONFIG_CHANGED"
        assert len(provider.calls) == 1
        c.delete(path).raise_for_status()
        assert count(tmp_path) == 0


def test_alias_rewind_restart(tmp_path):
    provider = Local()
    with client(tmp_path, provider) as c:
        path, data = prepare(c, ALIAS, 9, 17)
        first = card(c, path, data)
        assert draw(c, path, data, first["profile_ref"]).json()["code"] == "NO_APPEARANCE"
        assert draw(c, path, data, "fake").json()["code"] == "PROFILE_EXPIRED"
        move(c, path, 1, 26)
        data["revision"] = 2
        ref = card(c, path, data)["profile_ref"]
        assert not provider.calls and draw(c, path, data, ref).is_success
        assert provider.calls == [("穿蓝色长袍",)]
    with client(tmp_path, provider) as c:
        assert card(c, path, data)["image"]
        assert draw(c, path, data, ref).json()["code"] == "PROFILE_EXPIRED"
        move(c, path, 2, 17)
        assert draw(c, path, data, ref).status_code == 409 and count(tmp_path) == 0
        data["revision"] = 3
        assert not card(c, path, data)["appearance"]
    with client(tmp_path, provider) as c:
        move(c, path, 3, 26)
        data["revision"] = 4
        current = card(c, path, data)
        assert not current["image"] and current["appearance"][0]["via"]["start"] == 17
        assert len(provider.calls) == 1


@pytest.mark.parametrize(
    "raw",
    [PNG[:20], PNG[:-8] + b"bad data", b"<svg/>", "http://example.invalid", PNG + b"x" * 8388608],
)
def test_invalid_image_keeps_text(tmp_path, raw):
    provider = Local(raw)
    with client(tmp_path, provider) as c:
        path, data = prepare(c)
        data["candidate"] = 0
        result = draw(c, path, data, card(c, path, data)["profile_ref"])
        assert result.status_code == 502 and result.json()["code"] == "PORTRAIT_FAILED"
        assert (
            card(c, path, data)["highlights"] and count(tmp_path) == 0 and len(provider.calls) == 1
        )


@pytest.mark.parametrize("change", ["rollback", "delete", "config", "none", "timeout"])
def test_generation_wait_rechecks_and_coalesces(tmp_path, change, monkeypatch):
    started, release = threading.Event(), threading.Event()

    class Slow(Local):
        async def render(self, features):
            self.calls.append(features)
            started.set()
            await asyncio.to_thread(release.wait, 3)
            return PNG

    provider = Slow()
    if change == "timeout":
        monkeypatch.setattr("backend.portrait.RENDER_SECONDS", 0.1)
    with client(tmp_path, provider) as c, ThreadPoolExecutor(2) as pool:
        path, data = prepare(c, ALIAS, 9)
        refs = [card(c, path, data)["profile_ref"] for _ in range(2)]
        pending = pool.submit(draw, c, path, data, refs[0])
        try:
            assert started.wait(2)
            if change == "rollback":
                move(c, path, 1, 17)
            if change == "delete":
                c.delete(path).raise_for_status()
            if change == "config":
                provider.version = "changed"
            if change == "none":
                second = pool.submit(draw, c, path, data, refs[1])
            if change == "timeout":
                assert pending.result(timeout=1).status_code == 502
        finally:
            release.set()
        result = pending.result()
        assert (
            result.status_code
            == {"none": 200, "rollback": 409, "delete": 404, "config": 422, "timeout": 502}[change]
        )
        if change == "none":
            assert second.result().json()["image"] == result.json()["image"]
        assert len(provider.calls) == 1 and count(tmp_path) == int(change == "none")


def test_disable_renderer_then_profiles(tmp_path, monkeypatch):
    with client(tmp_path) as c:
        path, data = prepare(c, ALIAS, 9)
        result = card(c, path, data)
        assert result["service"] == "disabled" and result["appearance"]
        disabled = draw(c, path, data, result["profile_ref"])
        assert disabled.status_code == 503 and disabled.json()["code"] == "PORTRAIT_DISABLED"
    monkeypatch.setenv("ENABLE_PROFILE", "0")
    with client(tmp_path) as c:
        assert c.post(path + "/profile", json=data).status_code in (404, 405)
        assert not c.get(path + "/analysis?revision=1").json()["profiles"]
        assert c.post(path + "/ask", json={**data, "question": "第一次出现在哪里？"}).json()[
            "items"
        ]
        assert c.post(path + "/relations", json=data).is_success
        assert c.get(path + "/source?revision=1&start=9&end=11").json()["text"] == "林安"
        move(c, path, 1, 17)


def test_suffix_invariance_and_new_evidence(tmp_path):
    provider = Local()
    prefix = "🌊\n童瑜穿青色长衫。"
    middle = prefix + "童瑜帮助阿辰。"
    whole = middle + "童瑜手持折扇。"
    with client(tmp_path, provider) as c:
        for suffix in ("童瑜穿红衣。", "第三章 谜底\n童瑜是木匠。"):
            path, data = prepare(c, whole + suffix, 2, len(prefix))
            assert draw(c, path, data, card(c, path, data)["profile_ref"]).is_success
        assert provider.calls == [("穿青色长衫",)] * 2
        move(c, path, 1, len(middle))
        data["revision"] = 2
        assert card(c, path, data)["image"]
        move(c, path, 2, len(whole))
        data["revision"] = 3
        refreshed = card(c, path, data)
        assert not refreshed["image"]
        assert draw(c, path, data, refreshed["profile_ref"]).is_success
        assert provider.calls[-1] == ("穿青色长衫", "手持折扇")
        move(c, path, 3, len(prefix))
        data["revision"] = 4
        assert not card(c, path, data)["image"]


def test_external_renderer_is_never_enabled(tmp_path):
    provider = Local()
    provider.mode = "external"
    with client(tmp_path, provider) as c:
        path, data = prepare(c, ALIAS, 9)
        result = card(c, path, data)
        assert result["service"] == "disabled"
        assert draw(c, path, data, result["profile_ref"]).status_code == 503
        assert not provider.calls
