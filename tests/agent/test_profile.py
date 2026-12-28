"""Profile behavior through FastAPI and the scoped model adapter."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.reading_agent.llm.external import ExternalModel

DOCTOR = "医师林安左眉有一道浅疤，穿青色长衫。\n医师林安说：“我留下。”\n医师林安救下阿兰。"
CARPENTER = "木匠林安背着一把刨子。\n木匠林安打开木门。"
ALIAS = "阿宁穿蓝色长袍。\n林安救下阿兰。\n林安的别名是阿宁。"
EMPTY = {"identity": [], "appearance": [], "highlights": []}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")


def prepare(client, text, name="林安", cursor=None):
    key = client.post("/api/books", files={"file": ("山路.txt", text.encode())}).json()["id"]
    path = "/api/books/" + key
    client.patch(
        path + "/progress", json={"revision": 0, "cursor": cursor or len(text), "confirm": True}
    ).raise_for_status()
    selection = client.post(path + "/find", json={"revision": 1, "term": name}).json()["selection"]
    return path, {"selection": selection, "revision": 1}


def card(c, path, body):
    return c.post(path + "/profile", json=body).raise_for_status().json()


def values(items):
    return [i["value"] for i in items]


@pytest.mark.parametrize("reverse", [True, False])
def test_both_candidates_and_exact_sources(tmp_path, reverse):
    text = "\n".join([CARPENTER, DOCTOR] if reverse else [DOCTOR, CARPENTER])
    assert len(text) == 63
    text += "\n林安手持长剑。林安说：“是我。”"
    model = Local()
    with TestClient(create_app(tmp_path, model, samples=False)) as c:
        path, data = prepare(c, text)
        data["selection"] = {"start": 2, "end": 4}
        initial = card(c, path, data)
        assert not model.calls and all(not initial[k] for k in [*EMPTY, "image", "profile_ref"])
        assert {i["value"]: i["source"]["start"] for i in initial["choices"]} == {
            "医师": text.index(DOCTOR),
            "木匠": text.index(CARPENTER),
        }
        assert (
            c.post(path + "/profile", json={**data, "candidate": 1}).json()["code"]
            == "INVALID_RANGE"
        )
        for role, story, features in [
            ("医师", DOCTOR, ["左眉有一道浅疤", "穿青色长衫"]),
            ("木匠", CARPENTER, ["背着一把刨子"]),
        ]:
            result = card(c, path, {**data, "candidate": text.index(story)})
            assert result["engine"] == "model" and values(result["identity"]) == ["林安", role]
            assert values(result["appearance"]) == features
            assert [i["source"]["text"] for i in result["highlights"]] == story.splitlines()[1:]
            payload = model.calls[-1]
            assert payload["eligible"]["identity"] == payload["eligible"]["appearance"] == ["E1"]
            assert list(payload["evidence"].values()) == story.splitlines()
            for k in EMPTY:
                for item in result[k]:
                    q = item["source"]
                    assert text[q["start"] : q["end"]] == q["text"]
                    assert (
                        q["chapter"] == 1 and q["paragraph"] == text[: q["start"]].count("\n") + 1
                    )


@pytest.mark.parametrize(
    "text,name,expected",
    [
        (
            "青云门医师沈凝穿青色长衫。医师沈凝救下阿玉。沈凝说：“请进。”\n青山门医师沈凝穿红衣。",
            "沈凝",
            ["青云门医师", "青山门医师"],
        ),
        (
            "北桥学院教师涂夏穿白衫。教师涂夏打开门。南岸学院教师涂夏穿红衣。",
            "涂夏",
            ["北桥学院教师", "南岸学院教师"],
        ),
    ],
)
def test_same_title(tmp_path, text, name, expected):
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = prepare(c, text, name)
        assert values(card(c, path, data)["choices"]) == expected
        chosen = card(c, path, {**data, "candidate": 0})
        assert not chosen["highlights"] and len(chosen["appearance"]) == 1


def test_rule_attribution_and_deduplication(tmp_path):
    text = (
        "古遥自称是医师。古遥是青云门的弟子。古遥的化名为小遥。\n"
        "古遥看见白露身穿红衣。听说古遥身穿青色长衫。\n"
        "古遥救下阿玉。古遥救下阿玉。白露说：“古遥是将军。”\n"
        "古遥决定留下。古遥说：“我去。”古遥打开木门。古遥手持长剑"
    )
    with TestClient(create_app(tmp_path, samples=False)) as c:
        result = card(c, *prepare(c, text, "古遥"))
        assert [(i["kind"], i["value"]) for i in result["identity"]] == [
            ("姓名", "古遥"),
            ("自称", "医师"),
            ("身份", "弟子"),
            ("所属", "青云门"),
            ("别名", "小遥"),
        ]
        assert not result["appearance"]
        assert [i["source"]["text"] for i in result["highlights"]] == [
            "古遥救下阿玉。",
            "古遥决定留下。",
            "古遥说：“我去。”",
        ]


def test_alias_conflict_and_contradiction(tmp_path):
    with TestClient(create_app(tmp_path, samples=False)) as c:
        for text in [
            "听说林安的别名是阿宁。阿宁穿蓝袍。",
            "林安的别名是阿宁。朱月的别名是阿宁。阿宁穿蓝袍。",
            "林安穿红衣。林安穿白衣。",
            "林安穿青衣的是妹妹。",
            "林安不是木匠。林安并未救下阿阳。",
        ]:
            result = card(c, *prepare(c, text))
            assert not result["appearance"] and not result["highlights"]


class Local:
    front = 0
    ready = True

    def __init__(self):
        self.calls = []

    async def probe(self):
        pass

    async def close(self):
        pass

    async def extract(self, *args):
        return []

    async def foreground(self, schema, prompt, data, tokens):
        assert schema.__name__ == "ProfileSelection"
        self.calls.append(data)
        return data["eligible"]


@pytest.mark.parametrize(
    "failure,reason",
    [
        ("orphan", "invalid_selection"),
        ("field", "invalid_selection"),
        ("unknown", "invalid_selection"),
        ("timeout", "timeout"),
        ("network", "unavailable"),
        ("protocol", "invalid_response"),
    ],
)
def test_bad_selection_starts_clean(tmp_path, failure, reason):
    class Broken(Local):
        async def foreground(self, *args):
            valid = await super().foreground(*args)
            if failure == "timeout":
                raise TimeoutError
            if failure == "network":
                raise httpx.ReadError("failed")
            if failure == "protocol":
                return {**EMPTY, "text": "补写"}
            if failure == "orphan":
                return {**valid, "identity": []}
            if failure == "field":
                return {**valid, "appearance": valid["highlights"]}
            return {**valid, "appearance": ["E99"]}

    model = Broken()
    with TestClient(create_app(tmp_path, model, False)) as c:
        path, data = prepare(c, ALIAS)
        result = card(c, path, data)
        assert result["fallback"] == reason and result["engine"] == "rules"
        assert len(model.calls) == 1 and "fallback" in result["tools"]
        model.ready = False
        offline = card(c, path, data)
        for k in [*EMPTY, "steps"]:
            assert result[k] == offline[k]


def test_alias_boundaries_model_and_suffix(tmp_path):
    model = Local()
    with TestClient(create_app(tmp_path, model, False)) as c:
        for suffix in ["后文另有其人。", "林安穿红衣。"]:
            path, _ = prepare(c, ALIAS + suffix, cursor=17)
            for rev, end in enumerate([17, 26, 17, 26], 1):
                if rev > 1:
                    c.patch(
                        path + "/progress",
                        json={"revision": rev - 1, "cursor": end, "confirm": True},
                    ).raise_for_status()
                result = card(c, path, {"revision": rev, "selection": {"start": 9, "end": 11}})
                payload = model.calls[-1]
                assert result["highlights"][0]["source"]["text"] == "林安救下阿兰。"
                assert result["engine"] == "model" and suffix not in str(payload)
                if end == 17:
                    assert not result["appearance"] and "阿宁" not in str(payload)
                else:
                    (feature,) = result["appearance"]
                    assert feature["via"]["start"] == 17 and feature["via"]["end"] == 26
                    assert feature["source"]["start"] == 0 and feature["source"]["end"] == 8
                    assert feature["max_input_end"] == 26 and payload["dependencies"]
        assert model.calls[:4] == model.calls[4:]


def test_external_opt_in_and_abstain(tmp_path, monkeypatch):
    model = ExternalModel(base_url="http://127.0.0.1", api_key="test", model="fixture")
    calls = []

    async def answer(schema, prompt, data, tokens):
        calls.append(data)
        return EMPTY

    monkeypatch.setattr(model, "foreground", answer)
    with TestClient(create_app(tmp_path, model, False)) as c:
        path, data = prepare(c, ALIAS)
        assert card(c, path, data)["engine"] == "rules" and not calls
        result = card(c, path, {**data, "use_external": True})
        assert len(calls) == 1 and result["engine"] == "model" and not result["fallback"]
        assert values(result["identity"]) == ["林安"] and not result["appearance"]
        assert not result["highlights"]


def test_rollback_while_selecting(tmp_path):
    started, release = threading.Event(), threading.Event()

    class Slow(Local):
        async def foreground(self, *args):
            started.set()
            await asyncio.to_thread(release.wait, 4)
            return EMPTY

    with TestClient(create_app(tmp_path, Slow(), False)) as c, ThreadPoolExecutor(1) as pool:
        path, data = prepare(c, ALIAS)
        pending = pool.submit(c.post, path + "/profile", json=data)
        try:
            assert started.wait(3)
            c.patch(
                path + "/progress", json={"revision": 1, "cursor": 17, "confirm": True}
            ).raise_for_status()
        finally:
            release.set()
        assert pending.result().status_code == 409


def test_same_role_and_unattributed_speech(tmp_path):
    story = "猎户何珂看着窗外。医师何珂穿白衣。另一个医师何珂穿黑衣。何珂说：“走吧。”"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = prepare(c, story, "何珂")
        first, second = card(c, path, data)["choices"]
        for option, detail in ((first, "穿白衣"), (second, "穿黑衣")):
            chosen = card(c, path, {**data, "candidate": option["source"]["start"]})
            assert values(chosen["appearance"]) == [detail] and not chosen["highlights"]


def test_titles_and_claims(tmp_path):
    text = "“何珂公子，请留步。”\n来人正是河西盟现任盟主，何珂！\n何珂在家中排行老二。"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        result = card(c, *prepare(c, text, "何珂"))
        assert {x["kind"]: x["value"] for x in result["identity"]} == {
            "姓名": "何珂",
            "称谓": "公子",
            "身份": "盟主",
            "所属": "河西盟",
            "排行": "老二",
        }


def test_field_limits_and_model_only_action(tmp_path):
    text = "第一章 河边\n闻溪把最后一袋干粮分给了孩子。\n第二章 山路\n闻溪决定留下。"

    class Reviewer(Local):
        async def foreground(self, *args):
            eligible = await super().foreground(*args)
            return {
                **EMPTY,
                "highlights": [
                    eid
                    for eid in eligible["highlights"]
                    if "干粮" in self.calls[-1]["evidence"][eid]
                ],
            }

    model = Reviewer()
    with TestClient(create_app(tmp_path, model, False)) as c:
        path, data = prepare(c, text, "闻溪")
        chosen = card(c, path, data)
        assert [i["source"]["chapter"] for i in chosen["highlights"]] == [1]
        model.ready = False
        assert [i["source"]["chapter"] for i in card(c, path, data)["highlights"]] == [2]
        model.ready = True
        for length in (10, 430):
            story = "\n".join(f"闻溪说：“第{i}次{'山' * length}。”" for i in range(10))
            result = card(c, *prepare(c, story, "闻溪"))
            evidence = model.calls[-1]["evidence"]
            assert len(evidence) == (8 if length == 10 else 5)
            assert sum(map(len, evidence.values())) <= 2200 and len(result["steps"]) <= 4


def test_local_transport_and_empty_column(tmp_path, monkeypatch):
    import json

    from backend.reading_agent.llm.sglang import Model

    class Fixture(Model):
        async def probe(self):
            pass

        async def extract(self, *args):
            return []

    monkeypatch.setenv("SGLANG_BASE_URL", "http://127.0.0.1:30000/v1")
    model = Fixture()
    model.ready = True
    requests = []

    async def reply(self, request):
        body = json.loads(request.content)
        requests.append(body["response_format"]["json_schema"]["name"])
        assert request.url.host == "127.0.0.1"
        data = json.loads(body["messages"][-1]["content"])
        selected = {**data["eligible"], "appearance": []}
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(selected)}}]}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reply)
    with TestClient(create_app(tmp_path, model, False)) as c:
        path, data = prepare(c, DOCTOR)
        result = card(c, path, data)
        assert requests == ["ProfileSelection"]
        assert result["engine"] == "model" and not result["appearance"] and result["highlights"]
        response = c.post(
            path + "/profile/portrait",
            json={**data, "service": "local", "profile_ref": result["profile_ref"]},
        )
        assert response.json()["code"] == "NO_APPEARANCE" and requests == ["ProfileSelection"]


def test_model_appearance_bound_includes_other_inputs(tmp_path):
    text = "闻溪手持长剑。闻溪打开门。"
    with TestClient(create_app(tmp_path, Local(), False)) as c:
        path, data = prepare(c, text, "闻溪")
        (feature,) = card(c, path, data)["appearance"]
        assert feature["source"]["end"] < feature["max_input_end"] == len(text)
