"""Verify input isolation by replaying one real plan on a different unread ending."""

import hashlib
import json
from copy import deepcopy

from backend.agent import ReadingAgent
from backend.reading_agent.llm.sglang import Model
from backend.reading_agent.observations import observer


class DifferentInput(RuntimeError):
    """Raised outside the agent's recoverable model failures."""


def fingerprint(schema, prompt, data, tokens):
    # Compare order as well as values. Nothing from this transcript is persisted.
    raw = json.dumps([schema.__name__, prompt, data, tokens], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).digest()


class CheckedModel(Model):
    """Serial evaluation only. Normal application requests never use this adapter."""

    def __init__(self):
        super().__init__()
        self.frames = []
        self.playback = False
        self.checked = 0
        self.skipped = 0
        self.incomplete = []
        self.mismatches = []

    async def request(self, schema, prompt, data, tokens):
        digest = fingerprint(schema, prompt, data, tokens)
        if self.playback:
            if not self.frames or self.frames[0][0] != digest:
                raise DifferentInput()
            return self.frames.pop(0)[1]
        frame = [digest, None]
        self.frames.append(frame)
        output = await super().request(schema, prompt, data, tokens)
        frame[1] = deepcopy(output)
        return output

    async def compare(self, agent, key, rev, selection, question, expected, case_id):
        if not self.frames:
            self.skipped += 1
            return
        if any(frame[1] is None for frame in self.frames) or expected["fallback"] == "timeout":
            self.incomplete.append(case_id)
            self.frames.clear()
            return
        token = observer.set(None)
        self.playback = True
        try:
            replica = ReadingAgent(agent.store, self, version=agent.version)
            actual = await replica.run(key, rev, selection, question)
            if self.frames or actual != dict(expected, book_id=key, revision=rev):
                raise DifferentInput()
            self.checked += 1
        except DifferentInput:
            self.mismatches.append(case_id)
        finally:
            self.playback = False
            self.frames.clear()
            observer.reset(token)

    def summary(self):
        return {
            "verified": self.checked,
            "skipped": self.skipped,
            "incomplete": self.incomplete,
            "mismatches": self.mismatches,
        }
