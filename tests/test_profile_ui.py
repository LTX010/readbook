"""Run the built reader with local fixtures and no model server."""

import base64

import pytest
from test_ui import pytestmark, run_reader

from backend.api.schemas import Change
from backend.main import create_app
from backend.storage import Store

__all__ = ["pytestmark"]

TEXT = (
    "第一章 遇见\n医师林安左眉有一道浅疤，穿青色长衫。\n医师林安说：“我留下。”\n医师林安救下阿兰。\n"
    "木匠林安背着一把刨子。\n木匠林安打开木门。\n阿宁穿蓝色长袍。\n"
    "第二章 揭示\n桑雨的别名是阿宁。\n桑雨救下白露。\n"
)


class Provider:
    version = "stub/1"

    def __init__(self):
        self.calls = []

    async def render(self, features):
        self.calls.append(features)
        if "背着一把刨子" in features:
            raise RuntimeError
        return base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )


@pytest.mark.parametrize(
    "scenario",
    [
        "profile320",
        "profile768",
        "profile1440",
        "profileLate",
        "profileRollback",
        "profileQuestions",
        "profileUnread",
    ],
)
def test_profile_reader(tmp_path, monkeypatch, scenario):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    store = Store(tmp_path, "v1-rules")
    try:
        for title, text in [
            ("远山", "第一章 远山\n渔夫童月救下程兰。"),
            ("同行", TEXT + "第三章 未读\n林安从未见过鹿平。"),
        ]:
            key = store.add(title + ".txt", text.encode())["id"]
            store.progress(key, Change(revision=0, cursor=min(len(text), len(TEXT)), confirm=True))
    finally:
        store.db.close()
    provider = Provider()
    run_reader(
        tmp_path, scenario, app=create_app(tmp_path, samples=False, portrait_provider=provider)
    )
    if scenario in ("profile320", "profile768", "profile1440"):
        assert provider.calls == [("左眉有一道浅疤", "穿青色长衫"), ("背着一把刨子",)]
    elif scenario in ("profileLate", "profileRollback"):
        assert len(provider.calls) == 1
    else:
        assert not provider.calls
