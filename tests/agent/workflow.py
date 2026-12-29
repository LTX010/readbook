"""Controlled V2 responses for tests that exercise one step of the real runtime."""


class WorkflowStub:
    ready = True
    steps = 1
    intent = "search"
    anchor = None

    def __init__(self, *, act=None, reflect=None, steps=1, intent="search", anchor=None):
        self.anchor = anchor
        self.steps = steps
        self.intent = intent
        if act is not None:
            self.act = act
        if reflect is not None:
            self.reflect = reflect

    async def understand(self, data):
        return {
            "intent": self.intent,
            "anchor": data["anchor"] if self.anchor is None else self.anchor,
            "goals": [f"查证第{i + 1}项" for i in range(self.steps)],
        }

    async def act(self, data):
        return {"tool": "finish" if data["observations"] else "search"}

    async def analyze(self, data):
        return {"support": [list(data["evidence"]) for _ in data["goals"]]}

    async def reflect(self, data):
        raise AssertionError("Unexpected selection")
