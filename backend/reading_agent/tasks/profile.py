"""The current literal reader card. No inferred identity is asserted."""

from ..tools.search import ReadingTools


def mentions(tools: ReadingTools, before=None):
    return {**tools.prefix.scope.fields(), **tools.mentions(before)}


def relationships(tools: ReadingTools):
    return {**tools.prefix.scope.fields(), "items": tools.relations()}
