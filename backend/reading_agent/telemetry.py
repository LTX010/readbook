"""Publish trace metadata without tool arguments, prompts or quotations."""

from .contracts import Observation


def public_steps(observations: list[Observation]):
    return [{k: step[k] for k in ("tool", "source", "ids")} for step in observations]
