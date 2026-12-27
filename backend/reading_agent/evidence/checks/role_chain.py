"""Require independent support for each link before attributing a role."""

import re

from ...language import DENY, VERBS, label

_POSITION = re.compile(r"担任|职位|职务|任职|身份|从事|职业|岗位")
_RECIPIENT = re.compile(
    r"^(?:请问|此前|当时)?(?P<giver>[\w·]{2,8}?)(?:把|将)?"
    r"(?:(?:赠送?|送|递|交付?|转交|寄)(?P<short>[\w·]{1,10}?)的(?:对象|人)|"
    r"(?P<item>[\w·]{1,12}?)(?:赠给|送给|交给|寄给|递给)(?:了)?(?:谁|哪位))"
)
_HELP = re.compile(rf"(?:{VERBS['HELP']})")
_DELIVERY = re.compile(
    rf"^(?P<giver>[\w·]{{2,8}}?)[把将](?P<item>[\w·]{{1,14}}?)(?:{VERBS['GIVE']})"
    r"(?:了)?(?P<receiver>[\w·]{2,8})[，。！？!？]?$"
)


def review_occupations(question, quotes):
    """Resolve a recipient, the person they helped and that person's position."""
    start = _RECIPIENT.search(question)
    if not start or not _HELP.search(question[start.end() :]) or not _POSITION.search(question):
        return None
    statements = {
        span: text.strip()
        for span, text in quotes.items()
        if label(text) == "QUOTE" and not DENY.search(text)
    }
    item = start["item"] or start["short"]
    origin = []
    for span, text in statements.items():
        delivery = _DELIVERY.match(text)
        if not delivery or delivery["giver"] != start["giver"]:
            continue
        if delivery["item"] == item or delivery["item"] == item + "子":
            origin.append((span, delivery["receiver"]))
    if len(origin) != 1:
        return []
    first, actor = origin[0]
    action = re.compile(rf"^{re.escape(actor)}(?:曾经|曾)?{_HELP.pattern}了?([\w·]{{2,8}})[。！]?$")
    help_events = [
        (span, match[1]) for span, text in statements.items() if (match := action.match(text))
    ]
    if len(help_events) != 1:
        return []
    second, person = help_events[0]
    role = re.compile(
        rf"^{re.escape(person)}(?:在[\w·]{{1,16}})?(?:是|担任|任职于|从事|任)[\w·]{{2,24}}"
    )
    organization = re.search(r"在([\w·]{2,16}?)(?:中|里|内)?(?:担任|任职|从事|的职)", question)
    positions = [
        span
        for span, text in statements.items()
        if role.match(text) and (not organization or organization[1] in text)
    ]
    return [first, second, *positions] if len(positions) == 1 else []
