"""Fixed observed pools from #22, #34 and #38, independent of model or search order."""

import pytest

from backend.reading_agent.contracts import Span
from backend.reading_agent.evidence.coverage import review_candidates, verify_group
from backend.reading_agent.evidence.verify import verify_selection
from backend.reading_agent.runtime.state import Session
from backend.reading_agent.tools.search import ReadingTools
from backend.text import Snapshot, TextIndex


def observed(q, lines, term=None):
    text = "\n".join(lines)
    prefix = TextIndex(text, [0]).prefix(Snapshot("proof", 1, len(text)))
    start = text.index(term) if term else 0
    tools = ReadingTools(prefix, Span(start, start + len(term)) if term else None, None)
    session = Session(tools, q)
    spans = []
    pos = 0
    for line in lines:
        spans.append((pos, pos + len(line)))
        pos += len(line) + 1
    session.register_evidence(reversed(spans), cursor=len(text), count=8, budget=2200, text=text)
    return session, spans


def require(q, lines, display, term=None):
    session, spans = observed(q, lines, term)
    review = review_candidates(session)
    assert review.code == "ready"
    assert verify_group(session, list(reversed(spans))) == [spans[i] for i in display]
    for i in range(len(spans)):
        assert not verify_group(session, spans[:i] + spans[i + 1 :])


DIALOGUES = [
    (
        "address",
        "周岚说巡展每次持续几天？",
        ["“周岚，巡展每次持续几天？”", "“巡展每次持续七天。”她回答道。"],
        [1],
    ),
    (
        "indirect",
        "按唐琳的说法，轮休一般能维持多少小时？",
        ["记者向唐琳问道：“轮休能维持多长时间？”", "她解释道：“轮休一般能维持六小时。”"],
        [1],
    ),
    (
        "turn",
        "老伯说晨雾每次存在几小时？",
        [
            "那位老人笑道：“你见过晨雾吗？”“我刚到，老伯能否讲讲？”",
            "“山谷里常有晨雾，这种雾只会存在两小时时间。”老人停下手中的活，接着说道。",
        ],
        [1],
    ),
    ("quoted", "陈飞说彩排每次要花多少分钟？", ["陈飞低声说：“彩排每次要花十五分钟。”"], [0]),
    ("speaker_after", "向宁说展览通常持续几周？", ["“展览通常持续三周。”向宁解释道。"], [0]),
    (
        "referring_count",
        "周晖说客轮每趟会预留几个席位？",
        ["“周晖，客轮每趟会预留几个席位？”", "“客轮每趟会预留五个席位。”他答道。"],
        [1],
    ),
    (
        "reported_transfer",
        "按照船长的说法，肖南把物资交给了谁？",
        ["“船长，肖南把物资交给谁了？”", "他回答：“肖南把物资交给了傅明。”"],
        [1],
    ),
    (
        "request",
        "店员说熏香每次燃烧几分钟？",
        ["“店员，请说说熏香每次能燃烧多久？”", "“熏香每次能燃烧十二分钟。”"],
        [1],
    ),
    (
        "position",
        "潘晴说访客每天能停留几小时？",
        ["主持人问潘晴：“访客每天能停留多久？”", "“访客每天能停留三小时。”她说。"],
        [1],
    ),
    (
        "continuation",
        "贺林说野营每次持续几天？",
        ["贺林解释道：“说说我们周末的野营。”", "他接着补充道：“野营每次持续三天。”"],
        [1],
    ),
]
OWNERSHIP = [
    (
        "ownership",
        "沈兰猜测文保员曾经拥有哪种乐器？",
        ["霜叶是一种乐器。", "沈兰说：“文保员以前可能是霜叶的主人。”"],
        [1],
    ),
    ("direct", "程瑜过去收藏过哪种瓷器？", ["程瑜过去收藏过秋月。", "展品秋月属于瓷器。"], [0]),
    ("inline", "张桥曾经拥有什么相机？", ["张桥曾经拥有一台名叫长风的相机。"], [0]),
    ("predicate", "魏勤曾经保管过哪件工具？", ["这件工具名叫朝露。", "魏勤曾保管过朝露。"], [1]),
    ("inversion", "林叶曾经持有哪件藏品？", ["云舟是一件藏品。", "云舟的持有人曾经是林叶。"], [1]),
    (
        "guess",
        "许平推测守夜人曾经拥有哪种宝石？",
        [
            "星雨是宝石的一种。",
            "许平停了一会儿，缓缓说道：“那位守夜人可能就是旧日的领班，而他，也曾经是星雨的主人！”",
        ],
        [1],
    ),
    (
        "category_rank",
        "苏梅猜测领航员曾经拥有哪种帆船？",
        ["在帆船榜排名第三的‘远星’刚刚入港。", "苏梅推测领航员曾是远星的主人。"],
        [1],
    ),
    (
        "apposition",
        "贺希怀疑修复师以前收藏过什么雕塑？",
        ["“修复师过去可能收藏过半夏。”贺希说。", "半夏这种雕塑很少展出。"],
        [0],
    ),
    (
        "declaration",
        "季青拥有哪件乐器？",
        ["季青拥有青雀。", "馆藏登记记载，青雀是一件乐器。"],
        [0],
    ),
    (
        "turn_type",
        "方舟推测小提琴手曾经拥有什么画作？",
        [
            "月影是一幅画作。",
            "“方舟，你认为小提琴手曾经拥有什么画作？”",
            "他答道：“小提琴手以前可能是月影的主人。”",
        ],
        [2],
    ),
]
ELIDED = [
    (
        "bare_item",
        "江岑说向导曾经持有哪件藏品？",
        ["飞虹属于藏品。", "“江岑，向导曾经持有哪件藏品？”", "“飞虹。”她说。"],
        [1, 2],
    ),
    (
        "named_answer",
        "江岑说向导曾经持有哪件藏品？",
        ["飞虹属于藏品。", "“向导曾经持有哪件藏品？”", "“飞虹。”江岑说。"],
        [1, 2],
    ),
    (
        "bare_guess",
        "陆遥推测向导曾经持有哪件藏品？",
        ["“陆遥，向导曾经持有哪件藏品？”", "“可能是云山。”他回答。", "云山是一件藏品。"],
        [0, 1],
    ),
    (
        "named_short_duration",
        "叶青说冬训每次持续几周？",
        ["“叶青，冬训每次持续几周？”", "“三周。”叶青回答。"],
        [0, 1],
    ),
    (
        "tagged_guess",
        "沈兰猜测文保员曾经拥有哪种乐器？",
        ["霜叶是一种乐器。", "沈兰猜测：“文保员以前是霜叶的主人。”"],
        [1],
    ),
    (
        "brief",
        "叶青说冬训每次持续几周？",
        ["“叶青，冬训每次持续几周？”", "“三周。”她答道。"],
        [0, 1],
    ),
    (
        "partial",
        "周易说巡演每次能维持几天？",
        ["“周易，巡演每次能维持多久？”", "“每次维持五天。”他回答。"],
        [0, 1],
    ),
    ("bare", "陆川说露营通常持续几天？", ["“陆川，露营通常持续几天？”", "“六天。”"], [0, 1]),
    (
        "typed_pronoun",
        "江岑说向导曾经持有哪件藏品？",
        ["飞虹属于藏品。", "“江岑，向导曾经持有哪件藏品？”", "“他以前持有飞虹。”她说。"],
        [1, 2],
    ),
    (
        "typed_report",
        "据钟文的描述，船长过去收藏过哪种钟表？",
        ["“船长过去收藏过流沙。”钟文说。", "流沙是一种钟表。"],
        [0],
    ),
    ("stated", "张程提到程墨拥有哪种乐器？", ["张程提到程墨拥有云弦。", "云弦是一把乐器。"], [0]),
    (
        "sale",
        "按邵新转述的消息，冯杰把卡车卖给了谁？",
        ["邵新说：“听说冯杰把那辆卡车卖给了林可。”"],
        [0],
    ),
    (
        "donation",
        "按许平带来的消息，陈秋把旧琴捐给谁？",
        ["“许平，陈秋把旧琴捐给谁？”", "他答道：“听说陈秋把那把旧琴捐给了剧团。”"],
        [1],
    ),
    (
        "settled",
        "方宁推测馆长曾经拥有什么瓷器？",
        ["海棠属于瓷器。", "方宁说：“馆长可能曾经是海棠的主人。”"],
        [1],
    ),
    (
        "intention",
        "按何悦转述的消息，王岳准备把票卖给谁？",
        ["何悦说：“听说王岳想把剧院的票卖给乐团。”"],
        [0],
    ),
    (
        "doctor",
        "大夫说理疗每次持续几分钟？",
        [
            "医生问道：“你做过理疗吗？”“没有，大夫能否讲讲？”",
            "“理疗每次持续二十分钟。”医生解释道。",
        ],
        [1],
    ),
    (
        "rank_comparison",
        "卢青过去收藏过什么邮票？",
        ["晴空在邮票榜上排名第三，仅次于清雨。", "卢青曾经收藏过清雨。"],
        [1],
    ),
    (
        "plain_report",
        "按陶青的说法，韩林把颜料捐给了谁？",
        ["陶青说：“韩林把颜料捐给了画室。”"],
        [0],
    ),
    (
        "typed_appositive",
        "陶青推测队长曾经持有哪种工具？",
        ["锐风这种工具从未停产。", "陶青低声说：“队长以前可能是锐风的持有人。”"],
        [1],
    ),
]

THREATS = [
    ("owner_denial", "declaration", ["季青拥有青雀。", "青雀属于乐器。", "季青并没有拥有青雀。"]),
    (
        "other_reply",
        "bare_item",
        ["飞虹属于藏品。", "“江岑，向导曾经持有哪件藏品？”", "“飞虹。”吴锦回答。"],
    ),
    (
        "missing_tense",
        "bare_item",
        ["飞虹属于藏品。", "“江岑，向导持有哪件藏品？”", "“飞虹。”她说。"],
    ),
    (
        "other_action",
        "bare_item",
        ["飞虹属于藏品。", "“江岑，向导曾经购买哪件藏品？”", "“飞虹。”她说。"],
    ),
    (
        "no_item_certainty",
        "bare_item",
        ["飞虹属于藏品。", "“江岑，向导曾经持有哪件藏品？”", "“可能是飞虹。”她说。"],
    ),
    (
        "anonymous_reply",
        "named_answer",
        ["飞虹属于藏品。", "“向导曾经持有哪件藏品？”", "“飞虹。”她说。"],
    ),
    (
        "missing_guess",
        "bare_guess",
        ["“陆遥，向导曾经持有哪件藏品？”", "“是云山。”他回答。", "云山是一件藏品。"],
    ),
    (
        "speculative_tag_is_not_a_fact",
        "typed_report",
        ["钟文猜测：“船长过去收藏过流沙。”", "流沙是一种钟表。"],
    ),
    ("other_speaker", "address", ["“周岚，巡展每次持续几天？”", "“巡展每次持续七天。”唐浩说。"]),
    (
        "third_party",
        "address",
        ["“周岚的文章说巡展每次持续几天？”", "“巡展每次持续七天。”他回答道。"],
    ),
    (
        "diverted",
        "address",
        ["“周岚，巡展每次持续几天？”", "唐浩推开了门。", "“巡展每次持续七天。”她回答道。"],
    ),
    (
        "same_title",
        "address",
        ["“周岚，巡展每次持续几天？”", "第二章 隔日", "“巡展每次持续七天。”她回答道。"],
    ),
    ("not_asked", "address", ["“周岚，巡展每次持续七天。”", "“巡展每次持续七天。”她回答道。"]),
    ("other_subject", "address", ["“周岚，巡展每次持续几天？”", "“展会每次持续七天。”她回答道。"]),
    ("opposite_claim", "address", ["周岚说：“巡展每次不会持续七天。”"]),
    ("different_unit", "address", ["周岚说：“巡展每次持续七周。”"]),
    ("two_possible_durations", "address", ["周岚说：“巡展每次持续七天或是三天。”"]),
    (
        "two_vocatives",
        "address",
        ["“周岚，唐浩，巡展每次持续几天？”", "“巡展每次持续七天。”他答道。"],
    ),
    (
        "redirected_prompt",
        "address",
        ["记者向唐浩问道：“周岚，巡展每次持续几天？”", "“巡展每次持续七天。”他回答道。"],
    ),
    ("speculation", "address", ["周岚说：“我猜巡展每次持续七天。”"]),
    ("conditional", "address", ["周岚说：“如果巡展每次持续七天就好了。”"]),
    ("planning", "address", ["周岚说：“计划巡展每次持续七天。”"]),
    ("not_the_fact", "address", ["周岚说：“有人听说巡展每次持续七天？”"]),
    ("embedded", "address", ["周岚说：“张平说巡展每次持续七天。”"]),
    ("shift", "address", ["周岚停下脚步，唐浩走过来，轻声说道：“巡展每次持续七天。”"]),
    ("new_subject", "address", ["周岚停下脚步，唐浩点点头，轻声说道：“巡展每次持续七天。”"]),
    ("two_answers", "address", ["周岚说：“巡展每次持续七天。”", "周岚说：“巡展每次持续五天。”"]),
    ("conflict_in_turn", "address", ["周岚说：“巡展每次持续七天。巡展每次持续五天。”"]),
    ("conditional_clause", "address", ["周岚说：“如果天气好，巡展每次持续七天。”"]),
    (
        "incidental_topic",
        "address",
        ["“周岚，你想去剧院吗？”记者举起巡展的门票。", "“巡展每次持续七天。”她回答道。"],
    ),
    (
        "different_listener",
        "address",
        ["“周岚，巡展每次持续几天？”他转头问唐浩。", "“巡展每次持续七天。”他回答道。"],
    ),
    (
        "other_addressee",
        "address",
        ["“周岚，巡展每次持续几天？”他对唐浩问道。", "“巡展每次持续七天。”他回答道。"],
    ),
    ("narrator", "address", ["周岚说：“巡展每次持续几天？”“巡展每次持续七天。”唐浩答道。"]),
    ("two_people", "address", ["“周岚和张川，巡展每次持续几天？”", "“巡展每次持续七天。”她回答。"]),
    ("wrong_period", "position", ["潘晴说：“访客每周能停留三小时。”"]),
    (
        "stale",
        "continuation",
        ["贺林说：“野营。”", "他看了唐浩一眼。", "他接着说：“野营每次持续三天。”"],
    ),
    (
        "after_interruption",
        "continuation",
        ["贺林说：“说说野营。”唐浩点点头。", "他接着说：“野营每次持续三天。”"],
    ),
    (
        "turn_wrong_address",
        "turn",
        [
            "老人说：“你见过晨雾吗？”“我刚到，医生能否讲讲？”",
            "“晨雾一般只会存在两小时。”老人答道。",
        ],
    ),
    (
        "turn_changed",
        "turn",
        [
            "老人说：“你见过晨雾吗？”“我刚到，老伯能否讲讲？”",
            "“晨雾一般只会存在两小时。”青年答道。",
        ],
    ),
    (
        "turn_third",
        "turn",
        [
            "老人说：“你见过晨雾吗？”“我刚到，老伯能否讲讲？”",
            "“晨雾一般只会存在两小时。”老人和另一位医生说道。",
        ],
    ),
    ("unrelated_dispute", "address", ["周岚从未说：“巡展每次持续七天。”"]),
    ("no_repeat", "address", ["周岚说：“巡展有一次持续七天。”"]),
    ("anchor_mismatch", "indirect", ["唐琳说：“夏休一般能维持六小时。”"]),
    ("late_nested", "address", ["“巡展每次持续七天。”张兰说，周岚点点头。"]),
    (
        "wrong_transfer",
        "reported_transfer",
        ["“船长，肖南把物资交给谁了？”", "他回答：“傅明把物资交给了肖南。”"],
    ),
    (
        "denied_count",
        "referring_count",
        ["“周晖，客轮每趟会预留几个席位？”", "“客轮每趟不会预留五个席位。”他答道。"],
    ),
    (
        "unresolved_count",
        "referring_count",
        ["周晖问：“客轮每趟会预留几个席位？”", "“客轮每趟会预留五个席位。”他答道。"],
    ),
    (
        "name_no_owner",
        "ownership",
        ["霜叶是一种乐器。", "沈兰说：“文保员以前可能见过霜叶的主人。”"],
    ),
    (
        "changed_person",
        "ownership",
        ["霜叶是一种乐器。", "沈兰说：“文保员以前是医生。导演可能是霜叶的主人。”"],
    ),
    ("changed_source", "ownership", ["霜叶是一种乐器。", "陈思说：“文保员以前可能是霜叶的主人。”"]),
    ("no_guess", "ownership", ["霜叶是一种乐器。", "沈兰说：“文保员以前是霜叶的主人。”"]),
    ("negated", "ownership", ["霜叶是一种乐器。", "沈兰说：“文保员以前可能不是霜叶的主人。”"]),
    ("not_kind", "ownership", ["霜叶不是一种乐器。", "沈兰说：“文保员以前可能是霜叶的主人。”"]),
    ("shared_name", "ownership", ["云叶是一种乐器。", "沈兰说：“文保员以前可能是霜叶的主人。”"]),
    (
        "category_guess",
        "ownership",
        ["我猜霜叶是一种乐器。", "沈兰说：“文保员以前可能是霜叶的主人。”"],
    ),
    ("kind_only", "ownership", ["霜叶是一种乐器。", "沈兰说：“文保员以前可能是乐器的主人。”"]),
    ("other_kind", "ownership", ["霜叶是一种宝石。", "沈兰说：“文保员以前可能是霜叶的主人。”"]),
    ("same_clause", "ownership", ["霜叶在乐器旁边。", "沈兰说：“文保员以前可能是霜叶的主人。”"]),
    (
        "double",
        "ownership",
        [
            "霜叶是一种乐器。",
            "春晓是一种乐器。",
            "沈兰说：“文保员以前可能是霜叶的主人。”",
            "沈兰说：“文保员以前可能是春晓的主人。”",
        ],
    ),
    ("denied_object", "direct", ["秋月属于瓷器。", "程瑜过去没有收藏过秋月。"]),
    ("subtype", "direct", ["秋月和瓷器一起展出。", "程瑜过去收藏过秋月。"]),
    ("assume", "direct", ["秋月是一种瓷器。", "如果程瑜过去收藏过秋月，他应该知道。"]),
    ("kind_subject", "direct", ["秋月是一种瓷器。", "肖洋告诉程瑜过去收藏过秋月。"]),
    ("same_type", "direct", ["秋月是一种瓷器。", "程瑜过去把秋月寄给了白冰。"]),
    ("different_verb", "predicate", ["这件工具名叫朝露。", "魏勤曾收藏过朝露。"]),
    ("different_time", "predicate", ["这件工具名叫朝露。", "魏勤现在保管朝露。"]),
    (
        "second_predicate",
        "predicate",
        ["这件工具名叫朝露。", "魏勤以前保管的工具叫白霜，没见过朝露。"],
    ),
    ("owner_role", "inversion", ["云舟是一件藏品。", "云舟的制造者曾经是林叶。"]),
    (
        "other_modal",
        "ownership",
        ["霜叶是一种乐器。", "沈兰说：“我可能赶不及了。文保员以前是霜叶的主人。”"],
    ),
    (
        "uncertain_definition",
        "ownership",
        ["传言，霜叶是一种乐器。", "沈兰说：“文保员以前可能是霜叶的主人。”"],
    ),
    (
        "extra_person",
        "guess",
        ["星雨是宝石的一种。", "许平说：“守夜人可能就是站长和司机，而他，曾是星雨的主人。”"],
    ),
    (
        "different_rank",
        "category_rank",
        ["汽车榜排名第三的‘远星’刚刚到港。", "苏梅推测领航员曾是远星的主人。"],
    ),
    (
        "ranking_owner",
        "category_rank",
        ["帆船榜排名第三的‘远星’的主人到了。", "苏梅推测领航员曾是远星的主人。"],
    ),
    (
        "rank_passenger",
        "category_rank",
        ["帆船榜排名第三的‘秋明’出发了，远星在码头。", "苏梅推测领航员曾是远星的主人。"],
    ),
    (
        "contradictory",
        "declaration",
        ["季青拥有青雀。", "有人说青雀是一件乐器。", "青雀并不是一种乐器。"],
    ),
    ("parrot", "declaration", ["季青拥有青雀。", "青雀是一件乐器吗？"]),
    ("mixed_same_line", "declaration", ["季青拥有青雀。", "青雀是一件乐器。青雀不是乐器。"]),
    (
        "conditional_apposition",
        "apposition",
        ["“修复师过去可能收藏过半夏。”贺希说。", "如果半夏这种雕塑存在的话。"],
    ),
    (
        "opposite_predicate",
        "turn_type",
        [
            "月影是一幅画作。",
            "“方舟，你认为小提琴手曾经拥有什么画作？”",
            "他答道：“小提琴手以前可能见过月影的主人。”",
        ],
    ),
    ("identical_suffix", "declaration", ["季青拥有青雀。", "大青雀是一件乐器。"]),
    ("longer_name", "declaration", ["季青拥有青雀。", "青雀这种乐器架只在冬天销售。"]),
    ("denied_kind", "declaration", ["季青拥有青雀。", "青雀属于乐器。青雀从来都不是乐器。"]),
    ("reversed_kind", "declaration", ["季青拥有青雀。", "青雀是一件乐器。", "青雀不算乐器。"]),
    ("quoted_false", "declaration", ["季青拥有青雀。", "书上说：“青雀是一件乐器。”这句话是错的。"]),
    ("past_plan", "intention", ["何悦说：“听说王岳把剧院的票卖给了乐团。”"]),
    ("denied_plan", "intention", ["何悦说：“听说王岳并不想把剧院的票卖给乐团。”"]),
    ("future_plan", "sale", ["邵新说：“听说冯杰想把卡车卖给了林可。”"]),
    ("wrong_item", "sale", ["邵新说：“听说冯杰把那辆汽车卖给了林可。”"]),
    ("mismatched_intent", "sale", ["邵新说：“听说冯杰把卡车租给了林可。”"]),
    ("wrong_report", "sale", ["有人说：“听说冯杰把卡车卖给了林可。”"]),
    ("disputed_sale", "sale", ["邵新说：“冯杰把卡车卖给了林可。冯杰把卡车卖给了夏如。”"]),
    (
        "wrong_requested_type",
        "typed_pronoun",
        ["飞虹属于藏品。", "“江岑，向导曾经持有哪件工具？”", "“他以前持有飞虹。”她说。"],
    ),
    (
        "different_role_suffix",
        "typed_pronoun",
        ["飞虹属于藏品。", "“江岑，副向导曾经持有哪件藏品？”", "“他以前持有飞虹。”她说。"],
    ),
    (
        "wrong_pronoun",
        "typed_pronoun",
        ["飞虹属于藏品。", "“江岑，司机曾经持有哪件藏品？”", "“他以前持有飞虹。”她说。"],
    ),
    ("wrong_question", "brief", ["“叶青，冬训每次准备几周？”", "“三周。”她回答。"]),
    ("wrong_duration", "brief", ["“叶青，冬训每次持续几周？”", "“三天。”她回答。"]),
    ("two_questions", "brief", ["“叶青，冬训和春训每次持续几周？”", "“三周。”她回答。"]),
    ("unclear_reply", "brief", ["“叶青，冬训每次持续几周？”", "“大约三周。”她回答。"]),
    ("unsolicited", "brief", ["叶青在聊天。", "“三周。”她回答。"]),
    ("reversed_claim", "typed_report", ["“船长过去收藏过流沙。”钟文说。", "流沙卖给了钟表厂。"]),
    (
        "type_shift",
        "typed_report",
        ["“船长过去收藏过流沙。”钟文说。", "流沙是一种钟表。这句话是错的。"],
    ),
    ("different_subj", "stated", ["张程提到张青拥有云弦。", "云弦是一把乐器。"]),
    ("negated_user", "stated", ["张程说：“程墨不曾拥有云弦。”", "云弦是一把乐器。"]),
    (
        "missing_kind",
        "rank_comparison",
        ["晴空在邮票榜上排名第三，清雨收藏了它。", "卢青曾经收藏过清雨。"],
    ),
    (
        "adjacent_wrong",
        "doctor",
        [
            "店员问道：“你做过理疗吗？”“没有，大夫能否讲讲？”",
            "“理疗每次持续二十分钟。”医生解释道。",
        ],
    ),
    (
        "attribution_shift",
        "doctor",
        [
            "医生问道：“你做过理疗吗？”“没有，大夫能否讲讲？”",
            "“理疗每次持续二十分钟。”店员解释道。",
        ],
    ),
]
POSITIVE = {name: (q, lines, want) for name, q, lines, want in DIALOGUES + OWNERSHIP + ELIDED}


@pytest.mark.parametrize("case", POSITIVE)
def test_context_must_be_chosen_even_when_not_displayed(case):
    q, lines, display = POSITIVE[case]
    require(q, lines, display)


@pytest.mark.parametrize(
    "key,lines", [(key, lines) for _, key, lines in THREATS], ids=[name for name, _, _ in THREATS]
)
def test_unsupported_attributions_do_not_defer_to_keyword_matching(key, lines):
    session, _ = observed(POSITIVE[key][0], lines)
    assert review_candidates(session).code in {"conflict", "unverified"}


PAIRS = [
    ("它", "吴清用的“它”是指什么？", ["方文把银尺递给吴清。", "吴清用它量了一下桌子的宽度。"]),
    ("它们", "被命名晨光的“它们”是什么？", ["林清把花苗交给江源。", "江源给它们取名为晨光。"]),
    (
        "姨母",
        "那个拿出相片的“她”是谁？",
        ["杜梅是罗森的姨母。", "罗森喊了一声姨母，她拿出一张相片。"],
    ),
    (
        "林夏",
        "林夏门下的姐弟如何分工？",
        ["林夏有两个徒弟，姐姐叫纪芳，弟弟叫纪松。", "纪松负责收信，纪芳负责校对。"],
    ),
    (
        "他",
        "码头没有上船的“他”是纪芳还是纪松？",
        ["姐姐叫纪芳，弟弟叫纪松。", "姐姐在码头等弟弟。他到了却没上船。"],
    ),
    (
        "大山",
        "送信的大山是哪位队员，负责什么工作？",
        ["邱宏是通讯员，队员们管他叫大山。", "大山清晨送出第一封信。"],
    ),
    (
        "赵明",
        "赵明的学生怀疑哪件东西发出噪音？",
        ["邹宁是赵明的学生。", "邹宁怀疑机房的噪音来自旧风扇。"],
    ),
    (
        "宋倩",
        "宋倩的舅舅欠了什么钱，谁替他还的？",
        ["陆宇是宋倩的舅舅。", "杨帆替陆宇还清了欠下的房钱。"],
    ),
    (
        "紫箱",
        "箱子上写了什么，里面装哪些东西？",
        ["紫箱上写着访客登记。", "紫箱里面装着一本名册。"],
    ),
    (
        "出发",
        "改期前后分别在哪一天几点出发？",
        ["通知写着周一八点出发。", "站长把出发从周一改到周三，钟点照旧。"],
    ),
    (
        "齐雨",
        "按前后两段推算，齐雨抵达码头时是几点？",
        ["上午九点，船驶入了河口。", "半个小时后，齐雨抵达码头。"],
    ),
    ("陈星", "陈星的老师把蓝笔给了谁？", ["许安是陈星的老师。", "许安把蓝笔送给了唐笑。"]),
    ("陶青", "陶青是园丁的哪位亲属？", ["村里只有园丁程勇和木匠还在忙。", "陶青是程勇的母亲。"]),
    (
        "明信片",
        "明信片的收件人给冬雨递了什么？",
        ["程辉把明信片寄给乔蓝。", "乔蓝在门前把一本杂志递给冬雨。"],
    ),
    (
        "毛衣",
        "何阳的猜测和周月实际放毛衣的地点分别是哪里？",
        ["周月把毛衣放在抽屉里。", "何阳猜测毛衣还在箱子里。"],
    ),
    ("津贴", "津贴分给哪两位？", ["两位值班员分别是张原和白谷。", "这笔津贴分给两位值班员。"]),
    (
        "黑竹",
        "章北称为黑竹的那位船工全名叫什么？",
        ["章北管新来的船工叫黑竹。", "新来的船工全名杨宁。"],
    ),
    (
        "练习",
        "领队承认的歌声是在演出前多久唱的？",
        ["领队说：“我唱歌声很小，是练习那天。”", "练习比演出早了三天。"],
    ),
]


TRIPLES = [
    (
        "海宁",
        "海宁的师父从信封里发现了什么，卡片背面还有什么？",
        ["海宁的师父是柏川。", "柏川从信封里抽出一张卡片。", "卡片背面贴着一枚树叶。"],
    ),
    (
        "海星",
        "从海星发信到本人接回音相隔多久？",
        [
            "何飞是记录员，同事管他叫海星。",
            "海星在10:31发出第一封信。",
            "十一点，何飞接到了回音。",
        ],
    ),
    (
        "姐姐",
        "姐姐修改过什么，后来稿件到了哪位编辑手中？",
        [
            "姐姐叫施羽，妹妹叫施雪。",
            "施羽在稿件上修改了两处标点。",
            "施羽把稿件交给编辑方亮。",
        ],
    ),
    (
        "春潮",
        "笔名春潮和用春潮署名的分别是谁？",
        [
            "秋泉说：“我常用春潮这个名字。”",
            "有人寄来一封诗稿，署名是春潮。",
            "真正寄出诗稿的人是吴希，署名是她借用的。",
        ],
    ),
]


@pytest.mark.parametrize("term,q,lines", PAIRS + TRIPLES)
def test_role_or_pronoun_requires_every_member(term, q, lines):
    require(q, lines, range(len(lines)), term)


CASES = [
    (
        "dialogue",
        "那位领航员的全名叫什么？",
        ["“那位领航员的全名是什么？”", "“她名叫邵然。”"],
        "“她可能叫邵然。”",
    ),
    (
        "reply",
        "众人追问的青鸟，真名是谁？",
        ["“青鸟的真名呢？”", "“他的真名是李东。”"],
        "“飞鱼的真名是李东。”",
    ),
    (
        "pronouns",
        "“她”把“它”放到长椅上，这两个代词分别指什么？",
        ["程月从窗边拿起一把折伞。她没有撑开，而是把它放在长椅上。"],
        "程月从窗边拿起一把折伞。她没有撑开，而是把它放在书桌上。",
    ),
    (
        "pronoun_pair",
        "他把它藏进木柜，他和它各指谁或什么？",
        ["严东接住包裹。", "他把它藏进木柜。"],
        "他原想把它藏进木柜。",
    ),
    (
        "recipient",
        "将它放入纸箱的她是谁，它又是什么？",
        ["孟同把旧球衣递给安琳。", "她把它放入纸箱。"],
        "她把它放入了抽屉。",
    ),
    (
        "job_delivery",
        "保管员收到谁寄的图册，放在展厅哪里？",
        [
            "当日送货的人是保管员郭莹。",
            "路成把图册寄给郭莹。",
            "郭莹把图册带到了西侧展厅，放在玻璃柜内。",
        ],
        "郭莹把相册带到了西侧展厅，放在玻璃柜内。",
    ),
    ("origin", "乐谱是谁借给金晨的？", ["张峰把乐谱借给了金晨。"], "张峰把乐谱还给了金晨。"),
    (
        "handover",
        "样册经谁转交到了阮梅手里？",
        ["金星把样册交给邵静。", "邵静把样册转交给了阮梅。"],
        "邵静把报纸转交给了阮梅。",
    ),
    (
        "instructor",
        "罗琳以前教过哪位选手游泳？",
        ["罗琳曾经教选手丁原游泳，后来他们去了不同的城市。"],
        "罗琳曾经教选手丁原滑冰，后来他们去了不同的城市。",
    ),
    (
        "hearsay",
        "管理员是亲眼见到乘客离开的吗？",
        ["管理员说：“我听说那名乘客已经离开了。”"],
        "售票员说：“我听说那名乘客已经离开了。”",
    ),
    (
        "deduction",
        "车库是已经查明的声源，还是一种推测？",
        ["护工说：“我猜歌声是从车库传出来的。”"],
        "护工说：“我猜灯光是从车库照过来的。”",
    ),
    (
        "source",
        "关于画家写信的消息是什么性质？",
        ["传言那封信出自一名年轻的画家。"],
        "传言那张海报出自一名年轻的画家。",
    ),
    (
        "reported_age",
        "据说方舟几岁时学会游泳？",
        ["街坊说，据说方舟七岁就学会了游泳。"],
        "街坊说，据说童安七岁就学会了游泳。",
    ),
    (
        "denial",
        "关于开门的传闻和门卫的表态能互相印证吗？",
        ["有人听说仓库门曾被打开过。门卫没有承认。"],
        "有人听说仓库门曾被打开过。店主没有承认。",
    ),
    (
        "records",
        "日志和巡检单对最后运转时间的记载有什么矛盾？",
        ["日志注明水泵最后一次运转在上午九点。", "水泵巡检单却写着当日十点还有一次试运行。"],
        "电机巡检单却写着当日十点还有一次试运行。",
    ),
    (
        "midnight",
        "从演出开始到首次暂停过了几分钟？",
        ["节目单注明23:45开始演出。", "当晚演出准时开始。", "午夜过后八分钟，这是当晚第一次暂停。"],
        "午夜过后八分钟，这是当晚第二次暂停。",
    ),
    (
        "alias_conflict",
        "海螺和摄影师是同一个方鸣吗？",
        ["木匠方鸣用的化名是海螺。", "摄影师也叫方鸣，但他从未当过木匠。"],
        "摄影师也叫方鸣，他周末很喜欢做木工活。",
    ),
    (
        "dual_counts",
        "夜校的课程分为几期，每期需要几天？",
        ["夜校的课程共分为三期。", "每期需要七天。"],
        "每组需要七天。",
    ),
    (
        "conditional_number",
        "孙平说剧院每场要留出几个座位？",
        ["孙平说：“剧院每场要留出六个座位给老人。”"],
        "孙平说：“剧院每场要留出六个车位给来宾。”",
    ),
    (
        "modal_speaker",
        "纪兰推测吴凡以前有哪种职业？",
        ["纪兰低声说：“吴凡以前应该当过木匠。”"],
        "纪兰低声说：“吴凡以前应该请过木匠。”",
    ),
    (
        "said_transfer",
        "按照小队长的转述，董红把收据交给了谁？",
        ["小队长说：“听说董红把收据交给了蔡洁。”"],
        "小队长说：“听说蔡洁把收据交给了董红。”",
    ),
    (
        "handed_via",
        "船票经过梅岭的手，从谁那里传到了谁那里？",
        ["许华把船票递给梅岭。", "梅岭把船票转交给宋文。"],
        "梅岭把船票还给许华。",
    ),
    (
        "role_number",
        "方莹这位领队的工龄是几年？",
        ["带队的是方莹。", "这位领队的工龄是八年。"],
        "这位副手的工龄是八年。",
    ),
    (
        "reported_quantity",
        "据说参观团每批有几个人？",
        ["导游说：“我听说参观团每一批都有二十个人。”"],
        "导游说：“我听说参观团的车上有二十个人。”",
    ),
    (
        "paired_items",
        "点名册经贺明的手，从谁那里到了谁那里？",
        ["谢全把点名册交给贺明。", "贺明把点名册递给林洁。"],
        "贺明把点名册递给谢全。",
    ),
    (
        "name_workplace",
        "紫云和作家是同一个林为吗？",
        ["制鞋工林为用的化名是紫云。", "作家也叫林为，但他从没在鞋厂干过。"],
        "作家也叫林为，但他从没在车厂干过。",
    ),
    (
        "indirect_report",
        "按导演的说法，郭超把球鞋送给了谁？",
        ["导演听说郭超把球鞋送给了方楠。"],
        "编剧听说郭超把球鞋送给了方楠。",
    ),
    (
        "role_pair",
        "何君这位新导游的年龄是几岁？",
        ["“今天的导游是何君。”", "这位新导游的年龄是二十岁。"],
        "这位新导游的年龄大约是二十岁。",
    ),
    (
        "compare_actual",
        "林浩对药箱的猜测与打开后所见一致吗？",
        ["林浩猜测药箱里装着纱布。", "药箱里没有纱布，只有两瓶药水。"],
        "急救包里没有纱布，只有两瓶药水。",
    ),
    (
        "compare_explicit",
        "夏颜对储物柜的猜测和检查结果相符吗？",
        ["夏颜认为储物柜里可能有文件。", "检查发现储物柜里只有餐具。"],
        "夏颜说储物柜里肯定有文件。",
    ),
    (
        "handover_pronoun",
        "把它放上书架的她指谁，它又指什么？",
        ["韩悦接过一摞画册。", "她把它放上书架。"],
        "她把它放上餐桌。",
    ),
    (
        "painter_alias",
        "画山水的千帆是谁的笔名？",
        ["汪雨的笔名是千帆。", "千帆画了一幅山水。"],
        "千帆收到了一幅山水。",
    ),
    (
        "post_alias",
        "账单上青苗这个名字对应谁本人？",
        ["雷桐说：“我工作时用的是青苗这个名字。”", "青苗署名的账单上写着十四元。"],
        "青苗收到了账单上的退款。",
    ),
    (
        "name_surname",
        "那位店员的本名叫什么？",
        ["“那位店员的本名是什么？”", "“她姓周，名明月。”"],
        "“我估计她姓周，名明月。”",
    ),
    (
        "name_recollection",
        "他们问起青叶的真名叫什么？",
        ["“青叶？”他又问道：“她真名叫什么？”", "“我记得，她叫做周礼。”"],
        "“我记得，掌柜叫做周礼。”",
    ),
    (
        "name_report",
        "人们问起小鱼的真名叫什么？",
        ["“小鱼是外号。”顾平问：“她真名叫什么？”", "“我想想，好像……是叫做王清。”"],
        "“我还没有问过。”",
    ),
    (
        "speaker_after",
        "蒋哲说花店每周会送出几束花？",
        ["“花店每周会送出四束花。”蒋哲补充道。"],
        "“花店每周会送出四束花。”金乐补充道。",
    ),
    (
        "reported_assigned",
        "按院长的说法，朱荣把门卡交给了谁？",
        ["院长说：“朱荣把门卡交给了尹强。”"],
        "院长说：“朱荣把门卡借给了尹强。”",
    ),
    (
        "reported_reversed",
        "按照会长的讲述，吕平把文件寄给谁？",
        ["“吕平把文件寄给了白朗。”会长说。"],
        "“吕平把文件寄给了白朗。”副会长说。",
    ),
    (
        "first_time",
        "录像和门禁卡对首次进门时间的记录是否一致？",
        ["录像显示姜萍第一次进门时间为七点。", "门禁卡显示姜萍首次进门时间为八点。"],
        "门禁卡显示姜萍最后进门时间为八点。",
    ),
    (
        "interval_local",
        "从晚宴开始到第一次暂停用了多长时间？",
        ["流程表写着晚上八点晚宴开始。", "当晚晚宴按时开始。", "晚上九点，这是当晚首次暂停。"],
        "晚上九点，这是当晚第二次暂停。",
    ),
    (
        "role_rephrased",
        "程枫这位译者的年龄是多少岁？",
        ["书的译者是程枫。", "这位译者的年龄是四十岁。"],
        "这位译者的学生今年四十岁。",
    ),
    (
        "former_job",
        "简禾推测计雨过去有哪种职业？",
        ["简禾说：“计雨当年应该当过邮差的助手。”"],
        "简禾说：“计雨当年应该请过邮差的助手。”",
    ),
]


@pytest.mark.parametrize("case", CASES, ids=[r[0] for r in CASES])
def test_joint_proofs_and_minimal_mutations(case):
    _, q, lines, wrong = case
    require(q, lines, range(len(lines)))
    session, _ = observed(q, [*lines[:-1], wrong])
    assert review_candidates(session).code in {"conflict", "unverified"}


@pytest.mark.parametrize(
    "rule",
    [
        "魏松说：“如果下周达不到六段，那么就要离队。”",
        "“需要达到六段才能留队。”魏松说。",
        "魏松说测试最低要求是六段。",
        "魏松郑重地说道：“测试至少要达到六段才能留队。”",
    ],
)
def test_minimum_and_observed_reading_are_different_facts(rule):
    lines = ["魏松测试得了四段。", rule]
    for q, index in [("魏松在测试时说至少要达到几段才能留队？", 1), ("魏松测试得了几段？", 0)]:
        session, spans = observed(q, lines, "魏松")
        assert verify_group(session, [spans[index]]) == [spans[index]]
        assert not verify_group(session, [spans[1 - index]])


@pytest.mark.parametrize(
    "text",
    [
        "魏松完成测试。\n成绩：九分。",
        "魏松至少等了三天，测试得了九分。",
        "魏松说测试至少要九分钟。",
        "魏松说测试并不是至少要九分。",
        "魏松听说测试至少要九分。",
        "魏松说这次测试不到九分。",
        "魏松在场，沈遥说测试至少要九分。",
        "魏松说自己测试至少得了九分。",
        "魏松从没说过测试至少要九分才能留队。",
        "魏松从来不说测试至少要九分才能留队。",
        "魏松没有说测试至少要九分才能留队。",
        "魏松说自己刚刚入队，沈遥说测试至少要六分才能留队。",
        "魏松只说过自己得了五分，测试至少要六分才能留队这句话是沈遥说的。",
        "沈遥说测试至少要九分才能留队，魏松说他还不清楚。",
        "魏松说测试至少要九分才能留队的消息是假的。",
        "“测试至少要九分才能留队。”沈遥说，魏松表示赞同。",
    ],
)
def test_reject_incidental_or_unattributed_threshold(text):
    session, _ = observed("魏松说测试至少要几分才能留队？", text.splitlines(), "魏松")
    assert review_candidates(session).code == "unverified"


@pytest.mark.parametrize(
    "line",
    [
        "为古琴出价的人是沈遥，黎东在一旁观看。",
        "黎东说，为古琴喊价的人是沈遥。",
        "为古琴出价的人不是黎东，他没有那么多钱。",
        "有人猜测为古琴出价的人是黎东。",
        "为玉佩出价的人是黎东，他还看中了古琴。",
        "为玉佩出价的人是黎东，对于这把古琴，他没有兴趣。",
        "为古琴出价的人是黎东，这个说法并不属实。",
        "黎东看着沈遥为古琴出价三十两。",
        "黎东听说古琴起拍价八十两，决定出价。",
        "换了一件拍品。\n为古琴出价的人是黎东。",
        "另一个人又喊价了。\n为古琴出价的人是黎东。",
        "“九十两。”\n为古琴出价的人是黎东。",
        "第三章 重逢\n为古琴出价的人是黎东。",
    ],
)
def test_bid_needs_amount_speaker_and_item(line):
    session, _ = observed(
        "竞拍古琴时，黎东头一回出价多少？", ["“八十两。”", *line.splitlines()], "古琴"
    )
    assert review_candidates(session).code == "unverified"


@pytest.mark.parametrize("prefix", ["黎东为古琴出价八十两", "“八十两。”\n为古琴出价的人是黎东"])
@pytest.mark.parametrize(
    "tail,accepted",
    [
        ("，是真的吗？", False),
        ("，这绝不是事实。", False),
        ("，后来证实这是假的。", False),
        ("，这个消息并不可靠。", False),
        ("，这个说法不对。", False),
        ("，此事纯属捏造。", False),
        ("，这只是传闻。", False),
        ("，之后没有再出价。", True),
        ("，他手头没有多少钱了。", True),
        ("，余钱不多。", True),
    ],
)
def test_a_bid_can_be_contradicted_after_the_amount(prefix, tail, accepted):
    session, spans = observed("黎东为古琴出价多少？", (prefix + tail).splitlines(), "古琴")
    assert verify_group(session, spans) == (spans if accepted else [])


TRANSFER = "闻笛把铜镜交给顾恒。"
DESTINATION = "顾恒把铜镜藏进书柜。"
WHERE = "闻笛把铜镜交给谁，接手者把它藏在哪里？"


@pytest.mark.parametrize(
    "other",
    [
        "顾恒并未把铜镜藏进书柜。",
        "闻笛没有把铜镜交给顾恒。",
        "村里还有另一位闻笛。",
        "同行的两人都叫顾恒。",
        "顾恒又将铜镜转交给邵云。",
    ],
)
def test_omitted_custody_conflict_is_terminal(other):
    session, spans = observed(WHERE, [TRANSFER, other, DESTINATION], "闻笛")
    assert review_candidates(session).code == "conflict"
    assert not verify_group(session, [spans[0], spans[2]])


def test_selected_recipient_does_not_filter_a_competing_transfer():
    session, spans = observed(WHERE, [TRANSFER, DESTINATION, "闻笛把铜镜交给严鸣。"], "顾恒")
    assert review_candidates(session).code == "conflict"
    assert not verify_group(session, spans[:2])


@pytest.mark.parametrize("place", ["书柜或地窖", "书柜还是地窖", "未知的地方", "某个柜子"])
def test_destination_must_be_identifiable(place):
    candidate = DESTINATION.replace("书柜", place)
    session, _ = observed(WHERE, [TRANSFER, candidate], "闻笛")
    assert review_candidates(session).code != "ready"
    if "地窖" in place:
        session, spans = observed(WHERE, [TRANSFER, candidate, DESTINATION], "闻笛")
        assert review_candidates(session).code == "conflict"
        assert not verify_group(session, [spans[0], spans[2]])


@pytest.mark.parametrize(
    "first,second",
    [("08:10", "08:45"), ("上午八点一刻", "上午八点半"), ("下午三点十分", "15:25")],
)
def test_handoff_compares_full_readings(first, second):
    lines = [first + "，" + TRANSFER, second + "，" + DESTINATION]
    require(WHERE, lines, [0, 1], "闻笛")
    for before in (first, second):
        session, _ = observed(WHERE, [second + "，" + TRANSFER, before + "，" + DESTINATION])
        assert review_candidates(session).code == "conflict"


ARRIVAL = "船票和港务日志记载的靠岸时间相符吗？"
TIMES = ["船票上写着八点靠岸。", "港务日志记载九点靠岸。"]


@pytest.mark.parametrize(
    "other",
    [
        "港务日志记载九点离港，靠岸时有雾。",
        "港务日志没有记载靠岸时间，船票写着八点靠岸。",
        "港务日志记载未在九点靠岸。",
        "港务日志记载九点靠岸的说法已被证伪。",
    ],
)
def test_time_needs_an_affirmative_reading_of_the_same_event(other):
    session, _ = observed(ARRIVAL, [TIMES[0], other], "船票")
    assert review_candidates(session).code == "missing_fact"
    assert review_candidates(session).source_ids == ("E2",)


@pytest.mark.parametrize(
    "question,lines,term",
    [
        (ARRIVAL + "谁修改了船票？", TIMES, "船票"),
        ("孟谦为铜镜出价多少，后来谁买走了铜镜？", ["孟谦为铜镜出价五十元。"], "孟谦"),
        ("孟谦测得几分，谁负责记录？", ["孟谦测得九分。"], "孟谦"),
        ("孟谦测得几分以及谁负责记录？", ["孟谦测得九分。"], "孟谦"),
        (
            "孟谦的老师把书借给谁？",
            ["温林是孟谦的老师。", "另一个温林来了。", "温林把书借给李杰。"],
            "孟谦",
        ),
        (
            "孟谦的老师把书借给谁？",
            ["温林是孟谦的老师。", "温林把书借给李杰。温林把书借给张恒。"],
            "孟谦",
        ),
    ],
)
def test_specialist_must_verify_the_entire_request(question, lines, term):
    session, _ = observed(question, lines, term)
    assert review_candidates(session).code in {"unverified", "conflict"}


@pytest.mark.parametrize(
    "question",
    ["孟谦测得几分，孟谦说最低几分才能留队？", "孟谦说最低几分才能留队？孟谦测得几分？"],
)
def test_measurement_and_requirement_are_independently_required(question):
    lines = ["孟谦测得四分。", "孟谦说最低六分才能留队。"]
    require(question, lines, [0, 1], "孟谦")
    for distractor in ("孟谦测得四分钟。", "季雪测得四分。", "孟谦打算测得四分。"):
        session, _ = observed(question, [distractor, lines[1]], "孟谦")
        assert review_candidates(session).code == "unverified"


@pytest.mark.parametrize(
    "tail,valid",
    [
        ("孟谦否认了这次出价。", False),
        ("孟谦并未为铜镜出价。", False),
        ("孟谦没有为玉碗出价。", True),
        ("孟谦否认了为玉碗出价的传闻。", True),
        ("孟谦说他手头没有多少钱。", True),
    ],
)
def test_bid_denial_must_target_the_observed_offer(tail, valid):
    session, spans = observed("孟谦为铜镜出价多少？", ["孟谦为铜镜出价五十元。", tail], "铜镜")
    assert bool(verify_group(session, spans[:1])) == valid


@pytest.mark.parametrize("context", [True, False])
def test_creator_reply_needs_the_observed_and_selected_question(context):
    q = "画册是谁画的？"
    lines = ["“画册是谁画的？”", "“这是程雨画的。”"]
    session, spans = observed(q, lines, "画册")
    if context:
        require(q, lines, [0, 1], "画册")
    else:
        # Both paragraphs are visible, but the first never entered the pool.
        session = Session(session.tools, q)
        session.register_evidence(spans[1:], cursor=session.scope.cursor, count=8, budget=2200)
        assert review_candidates(session).code != "ready"
        assert not verify_selection(
            session, spans[1:], engine="model", intent="search", direct=False
        )


@pytest.mark.parametrize(
    "question,line",
    [
        ("陈默测得几公斤？", "陈默测得九公里。"),
        ("陈默测得几公里？", "陈默测得九公斤。"),
        ("陈默测得几分？", "传闻，陈默测得九分。"),
        ("陈默测得几分？", "陈默测得九分的说法是假的。"),
        ("陈默测得几分？", "陈默测得九分。陈默测得六分。"),
        ("陈默为陶瓶出价多少？", "预计，陈默为陶瓶出价九元。"),
        ("陈默为陶瓶出价多少？", "陈默为陶瓶出价九元。陈默为陶瓶出价六元。"),
        ("陈默说测试最低几分才能入选？", "陈默和邹林在场时邹林说测试最低九分才能入选。"),
        (
            "陈默说测试最低几分才能入选？",
            "陈默说测试最低九分才能入选。陈默说测试最低六分才能入选。",
        ),
    ],
)
def test_numeric_claim_must_be_unambiguous_and_confirmed(question, line):
    session, _ = observed(question, [line], "陈默")
    assert review_candidates(session).code == "unverified"


def test_different_notations_of_the_same_reading_do_not_conflict():
    session, spans = observed(ARRIVAL, [*TIMES, "港务日志记载09:00靠岸。"], "船票")
    assert verify_group(session, spans[:2]) == spans[:2]


@pytest.mark.parametrize(
    "line,kind",
    [
        ("何云推测顾茗曾是千帆的主人。", "GUESS"),
        ("何云转述顾茗说过的话。", "REPORTED"),
        ("何云自称船长。", "SELF_REPORT"),
        ("何云把书送给顾茗。", "QUOTE"),
    ],
)
def test_registered_and_displayed_kinds_agree_with_attribution(line, kind):
    session, spans = observed("何云说了什么？", [line], "何云")
    assert session.evidence["E1"].kind == kind
    assert session.tools.verify(spans)[0]["kind"] == kind


@pytest.mark.parametrize("suffix", ["时间为09:15。", "时刻是九点一刻。", "时间：上午九点十五分。"])
def test_explicit_clock_complement_belongs_to_the_preceding_action(suffix):
    lines = ["柜员寄出蓝色包裹，" + suffix, "邮局记录显示蓝色包裹于九点半寄出。"]
    q = "包裹的寄出时间和邮局记录相符吗？"
    require(q, lines, [0, 1], "蓝色包裹")
    other = lines[0].split("，")[0] + "，时间为十点。"
    session, spans = observed(q, [*lines, other], "蓝色包裹")
    assert review_candidates(session).code == "conflict"
    assert not verify_group(session, spans[:2])


@pytest.mark.parametrize(
    "first",
    [
        "柜员寄出蓝色包裹，签收时间为九点。",
        "柜员寄出蓝色包裹，九点开门。",
        "柜员寄出蓝色包裹，又登记了信件，时间为九点。",
        "柜员寄出蓝色包裹后退回了柜台，时间为九点。",
        "柜员寄出蓝色包裹。时间为九点。",
        "柜员未寄出蓝色包裹，时间为九点。",
        "柜员寄出蓝色包裹，时间为九点或十点。",
        "柜员打算寄出蓝色包裹，时间为九点。",
    ],
)
def test_clock_complement_cannot_borrow_another_action(first):
    q = "包裹的寄出时间和邮局记录相符吗？"
    lines = [first, "邮局记录显示蓝色包裹于九点半寄出。"]
    session, _ = observed(q, lines, "蓝色包裹")
    assert review_candidates(session).code in {"unverified", "conflict"}


@pytest.mark.parametrize(
    "q,line",
    [
        ("罗师傅给谁修理过车轮，收了工钱吗？", "罗师傅给顾林修理了车轮，却没收工钱。"),
        ("邱宁为谁清洗过地毯，开了票据吗？", "邱宁为叶云清洗了地毯，还开了票据。"),
        ("左明替谁整理了书架，领了奖品吗？", "左明替白舟整理了书架，但没有领奖品。"),
    ],
)
def test_followup_can_affirm_or_deny_the_second_action(q, line):
    require(q, [line], [0])


@pytest.mark.parametrize(
    "line",
    [
        "罗师傅给顾林修理了车轮。",
        "罗师傅给顾林修理了车轮，却没收材料费。",
        "罗师傅给顾林修理了车轮，顾林却没收工钱。",
        "顾林给罗师傅修理了车轮，却没收工钱。",
        "罗师傅没给顾林修理车轮，却收了工钱。",
        "罗师傅给顾林修理了车轮，可能没收工钱。",
        "罗师傅给顾林修理了车轮，打算收工钱。",
        "罗师傅给顾林修理了车轮，工钱由别人收了。",
        "罗师傅给顾林修理了车轮。另一位师傅收了工钱。",
        "罗师傅给顾林和姜云修理了车轮，却没收工钱。",
        "罗师傅给顾林修理了车轮，却没收工钱。罗师傅给顾林修理了车轮，收了工钱。",
    ],
)
def test_followup_needs_both_predicates_and_the_same_actor(line):
    session, _ = observed("罗师傅给谁修理过车轮，收了工钱吗？", [line], "罗师傅")
    assert review_candidates(session).code == "unverified"


@pytest.mark.parametrize(
    "other",
    [
        "罗师傅给顾林修理了车轮，收了工钱。",
        "罗师傅给陈丽修理了车轮。",
        "另一位罗师傅住在北边。",
        "另一位顾林住在楼下。",
    ],
)
def test_competing_followup_or_recipient_blocks_the_selected_answer(other):
    lines = ["罗师傅给顾林修理了车轮，却没收工钱。", other]
    session, spans = observed("罗师傅给谁修理过车轮，收了工钱吗？", lines, "罗师傅")
    assert review_candidates(session).code in {"unverified", "conflict"}
    assert not verify_group(session, spans[:1])


INSCRIPTION = "乔安捡到的卡片背面写了什么？"
PICKED_UP = "乔安捡到了一张绿色卡片。"
MARKED = "绿色卡片背面写着松林。"


@pytest.mark.parametrize(
    "question,lines",
    [
        (INSCRIPTION, [PICKED_UP, MARKED]),
        (INSCRIPTION, [PICKED_UP, "它的背面写着“松林”。"]),
        (INSCRIPTION, [PICKED_UP, "背面写着松林。"]),
        (INSCRIPTION, [PICKED_UP.replace("。", "，") + "背面写着松林。"]),
        (INSCRIPTION, [PICKED_UP + MARKED]),
        ("捡到的卡片背面写着什么？", [PICKED_UP, MARKED]),
        ("乔安捡到的绿色卡片背面写的是什么？", [PICKED_UP, MARKED]),
        ("乔安捡到的那张卡片背面写了什么？", [PICKED_UP, "这张卡片背面写着松林。"]),
        ("请问，陆远拿出的木牌的正面刻着什么？", ["陆远拿出一块旧木牌。", "旧木牌正面刻有星图。"]),
        ("苏雪找到的信封上画的是什么？", ["苏雪从抽屉里找到一个信封。", "信封上画了一只山雀。"]),
        ("兰姨收到的画册封面印了什么？", ["兰姨收到一本画册。", "画册的封面印着红枫。"]),
    ],
)
def test_inscription_requires_the_event_and_its_attribute(question, lines):
    require(question, lines, list(range(len(lines))))


@pytest.mark.parametrize(
    "lines",
    [
        [PICKED_UP],
        [MARKED],
        ["乔安看了看桌子。", "白蕾捡到了一张绿色卡片。", MARKED],
        ["乔安拿出了一张绿色卡片。", MARKED],
        ["乔安没捡到绿色卡片。", MARKED],
        ["乔安在门口看着白蕾捡到一张绿色卡片。", MARKED],
        ["据说乔安捡到一张绿色卡片。", MARKED],
        ["乔安捡到了两张绿色卡片。", "背面写着松林。"],
        ["乔安捡到一把钥匙和一张绿色卡片。", "背面写着松林。"],
        [PICKED_UP, "红色卡片背面写着松林。"],
        [PICKED_UP, "绿色卡片正面写着松林。"],
        [PICKED_UP, "绿色卡片背面画着松林。"],
        [PICKED_UP, "绿色卡片背面写着。"],
        [PICKED_UP, "绿色卡片背面写有。"],
        [PICKED_UP, "绿色卡片背面写着几个字。"],
        [PICKED_UP, "绿色卡片背面写着“松"],
        [PICKED_UP, "绿色卡片背面写着什么？"],
        [PICKED_UP, "绿色卡片背面可能写着松林。"],
        [PICKED_UP, "听说绿色卡片背面写着松林。"],
        [PICKED_UP, "绿色卡片背面没有写字。"],
        [PICKED_UP, "另一张绿色卡片背面写着松林。"],
        [PICKED_UP, "白蕾的绿色卡片背面写着松林。"],
        [PICKED_UP, "第二章 出发", "背面写着松林。"],
        [PICKED_UP, "乔安拿出一张照片。", "它的背面写着松林。"],
        [PICKED_UP + "白蕾打开信封。背面写着松林。"],
        [MARKED, PICKED_UP],
    ],
)
def test_inscription_rejects_incomplete_or_misattributed_facts(lines):
    session, spans = observed(INSCRIPTION, lines)
    assert review_candidates(session).code in {"unverified", "conflict"}
    assert not verify_group(session, spans)


@pytest.mark.parametrize(
    "extra",
    [
        "乔安捡到一张白色卡片。",
        "另一位乔安在附近散步。",
        "白蕾也捡到一张绿色卡片。",
        "白蕾又捡到另一张绿色卡片。",
        "乔安并未捡到绿色卡片。",
        "乔安从未捡到卡片。",
        "绿色卡片背面没有写字。",
        "绿色卡片背面什么也没写。",
        "绿色卡片背面写的不是松林。",
        "绿色卡片背面是空白的。",
        "绿色卡片背面写着雪原。",
    ],
)
def test_inscription_cannot_hide_conflict_by_selecting_a_valid_pair(extra):
    session, spans = observed(INSCRIPTION, [PICKED_UP, MARKED, extra], "乔安")
    assert review_candidates(session).code == "conflict"
    assert not verify_group(session, spans[:2])


def test_inscription_conflict_in_one_span_and_distinct_object_in_another():
    session, _ = observed(INSCRIPTION, [PICKED_UP, MARKED + "绿色卡片背面写着雪原。"])
    assert review_candidates(session).code == "conflict"
    lines = [PICKED_UP, "白蕾捡到一张红色卡片。", "红色卡片背面写着雪原。", MARKED]
    session, spans = observed(INSCRIPTION, lines, "乔安")
    assert verify_group(session, [spans[3], spans[0]]) == [spans[0], spans[3]]
    assert not verify_group(session, [spans[0], spans[2]])


def test_inscription_denial_on_the_other_side_or_a_different_object_is_not_a_conflict():
    lines = [PICKED_UP, MARKED, "红色卡片背面什么也没写。", "绿色卡片正面是空白的。"]
    session, spans = observed(INSCRIPTION, lines, "乔安")
    assert verify_group(session, spans[:2]) == spans[:2]


@pytest.mark.parametrize("index", [0, 1])
def test_inscription_visible_but_unobserved_member_cannot_complete_a_group(index):
    original, spans = observed(INSCRIPTION, [PICKED_UP, MARKED], "乔安")
    session = Session(original.tools, INSCRIPTION)
    session.register_evidence([spans[index]], cursor=session.scope.cursor, count=8, budget=2200)
    assert review_candidates(session).code == "unverified"
    assert not verify_selection(
        session, [spans[index]], engine="model", intent="search", direct=False
    )


def test_inscription_cannot_certify_an_additional_question():
    session, _ = observed(INSCRIPTION + "谁印的？", [PICKED_UP, MARKED], "乔安")
    assert review_candidates(session).code == "unverified"


def test_inscription_and_contents_still_require_the_complete_container_group():
    q = "顾岑找到的盒子上画了什么，里面装了什么？"
    lines = ["顾岑找到一只红盒子，红盒子上画着云朵。", "红盒子里装着一根丝带。"]
    require(q, lines, [0, 1], "红盒子")
    session, _ = observed(q, lines[:1], "红盒子")
    assert review_candidates(session).code == "unverified"
