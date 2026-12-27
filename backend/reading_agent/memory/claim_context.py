"""Boundary and speaker checks shared by extraction and indexed source review."""

import re

from ...text import HEADING

QUOTES = re.compile('[“”「」『』‘’"]')
PAIRS = (("“", "”", 1), ("「", "」", 2), ("『", "』", 4), ("‘", "’", 8))
TERMINATORS = "。！？!?"
STATEMENT = re.compile(r"[^。！？!?\r\n]+[。！？!?]+")
PAGE = 2048


def _advance(text, start, end, state):
    # Repeated paragraph-openers continue a quotation. For each style only
    # the last directed mark matters. Straight quotes toggle on odd counts.
    for opening, closing, bit in PAIRS:
        left = text.rfind(opening, start, end)
        right = text.rfind(closing, start, end)
        if left > right:
            state |= bit
        elif right > left:
            state &= ~bit
    if text.count('"', start, end) % 2:
        state ^= 16
    return state


class QuoteIndex:
    """Quote state at page boundaries, derived strictly from preceding code points."""

    def __init__(self):
        self.text = None
        self.states = bytearray([0])

    def inside(self, text, position):
        if text is not self.text:
            self.text = text
            self.states = bytearray([0])
        page = position // PAGE
        while page >= len(self.states):
            a = (len(self.states) - 1) * PAGE
            self.states.append(_advance(text, a, a + PAGE, self.states[-1]))
        return bool(_advance(text, page * PAGE, position, self.states[page]))


def complete_statement(text, start, end, limit, quotes):
    """A re-parsable fragment may still have lost a rumour or negation prefix."""
    if not 0 <= start < end <= limit <= len(text) or end - start > 480:
        return False
    if text[start].isspace() or not STATEMENT.fullmatch(text, start, end):
        return False
    before = start
    while before and text[before - 1] != "\n" and text[before - 1].isspace():
        before -= 1
    if before and text[before - 1] not in "\n" + TERMINATORS:
        return False
    if end < limit and text[end] in TERMINATORS:
        return False
    if QUOTES.search(text, start, end) or quotes.inside(text, start):
        return False
    # A chapter title can itself contain a terminal punctuation mark.
    line_start = text.rfind("\n", max(0, start - 128), start) + 1
    return not (start - line_start <= 128 and HEADING.match(text, line_start, limit))
