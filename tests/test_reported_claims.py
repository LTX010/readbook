"""Original conversations, minimal mutations and actual reading boundaries."""

import asyncio
from types import SimpleNamespace

import pytest

from backend.agent import ReadingAgent
from backend.main import Change
from backend.planning import MAX_CHARS, MAX_QUOTES, MAX_STEPS, Span
from backend.storage import Store

# Each case contains a question, its required records, and the index
# of the statement that directly answers the question. The rest locate
# the speaker or establish a name's category.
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


@pytest.fixture
def ask(tmp_path):
    db = Store(tmp_path, "rules")

    def run(question, lines, *, hidden="", selected=None, model=None):
        body = "\n".join(lines) + "\n"
        key = db.add("lesson.txt", (body + hidden).encode())["id"]
        rev = db.progress(key, Change(revision=0, cursor=len(body), confirm=True))["revision"]
        sel = None
        if selected is not None:
            off = body.index(selected)
            sel = Span(off, off + len(selected))
        result = asyncio.run(ReadingAgent(db, model).run(key, rev, sel, question))
        assert len(result["steps"]) <= MAX_STEPS
        seen = set()
        for step in result["steps"]:
            assert not step["source"] or step["source"] in seen
            seen.update(step["ids"])
        assert len(seen) <= MAX_QUOTES
        assert all(item["end"] <= len(body) for item in result["items"])
        return result

    try:
        yield run
    finally:
        db.db.close()


def citations(out):
    return [item["text"] for item in out["items"]]


@pytest.mark.parametrize("name", POSITIVE)
def test_claim_and_every_missing_link(ask, name):
    q, lines, want = POSITIVE[name]
    assert citations(ask(q, lines)) == [lines[i] for i in want]
    for i in range(len(lines)):
        partial = lines.copy()
        partial[i] = "看台空着。"
        assert ask(q, partial, hidden="\n".join(lines))["status"] == "INSUFFICIENT"


@pytest.mark.parametrize(
    "name,lines", [(k, x) for _, k, x in THREATS], ids=[item[0] for item in THREATS]
)
def test_false_links(ask, name, lines):
    q, gold, _ = POSITIVE[name]
    assert not citations(ask(q, lines, hidden="\n".join(gold)))


@pytest.mark.parametrize(
    "name",
    [
        "turn",
        "turn_type",
        "typed_pronoun",
        "intention",
        "partial",
        "declaration",
        "doctor",
        "bare_item",
        "bare_guess",
        "named_answer",
    ],
)
def test_group_cannot_hide_a_missing_qualifier(ask, name):
    q, lines, want = POSITIVE[name]
    calls = []

    async def choose(payload):
        calls.append(payload)
        assert sum(map(len, payload["evidence"].values())) <= MAX_CHARS
        if len(lines) > 1:
            ids = payload["joint_candidates"]["G1"]
            assert [payload["evidence"][x] for x in ids] == lines
            chosen = ["G1"] if omit is None else ids[:omit] + ids[omit + 1 :]
        else:
            chosen = list(payload["evidence"]) if omit is None else []
        return {
            "status": "EVIDENCE" if chosen else "INSUFFICIENT",
            "items": [{"kind": "QUOTE", "id": eid} for eid in chosen],
        }

    for omit in [None, *range(len(lines))]:
        result = ask(q, lines, model=SimpleNamespace(ready=True, choose=choose))
        assert result["engine"] == "model"
        assert citations(result) == ([lines[i] for i in want] if omit is None else [])
    assert len(calls) == 1 + len(lines)


@pytest.mark.parametrize(
    "case, anchor",
    [
        ("address", "周岚"),
        ("turn_type", "小提琴手"),
        ("typed_pronoun", "向导"),
        ("brief", "叶青"),
        ("declaration", "季青"),
        ("intention", "王岳"),
        ("reported_transfer", "肖南"),
        ("reported_transfer", "船长"),
    ],
)
def test_explicit_selection(ask, case, anchor):
    q, lines, want = POSITIVE[case]
    assert citations(ask(q, lines, selected=anchor)) == [lines[i] for i in want]


@pytest.mark.parametrize("selected", [None, "肖南"])
def test_selected_relation_still_needs_its_reporter(ask, selected):
    q, gold, _ = POSITIVE["reported_transfer"]
    for line in ["肖南把物资交给了傅明。", "副手说：“肖南把物资交给了傅明。”"]:
        assert not citations(ask(q, [line], selected=selected, hidden="\n".join(gold)))


def test_explicit_scope_of_a_conditional_in_an_earlier_claim(ask):
    q, _, _ = POSITIVE["address"]
    lines = ["周岚说：“据说以前这里经常下雪，来的人也少，现在不同了，巡展每次持续七天。”"]
    assert citations(ask(q, lines)) == lines


@pytest.mark.parametrize(
    "intro", ["唐浩说", "唐浩刚告诉我", "据我推测", "假设天气好", "我不相信", "我猜", "据说"]
)
def test_a_qualifier_cannot_be_lost_at_a_comma(ask, intro):
    duration, _, _ = POSITIVE["address"]
    assert not citations(ask(duration, [f"周岚说：“{intro}，巡展每次持续七天。”"]))
    holder, (kind, _, _), _ = POSITIVE["bare_item"]
    assert not citations(ask(holder, [kind, f"江岑说：“{intro}，向导以前持有飞虹。”"]))


@pytest.mark.parametrize("intro", ["我不相信", "据我推测", "谣言说", "他怀疑", "假设"])
def test_type_in_an_unverified_claim_is_not_a_definition(ask, intro):
    q, (owner, _), _ = POSITIVE["declaration"]
    assert not citations(ask(q, [owner, f"{intro}，青雀是一件乐器。"]))


@pytest.mark.parametrize(
    "line",
    [
        "周岚说服记者相信巡展每次持续七天。",
        "周岚说：“巡展每次持续七天，这个说法是错的。”",
        "“巡展每次持续七天。”周岚说，“这并不真实。”",
    ],
)
def test_persuasion_or_retraction_does_not_confirm_a_claim(ask, line):
    q, _, _ = POSITIVE["address"]
    assert not citations(ask(q, [line]))


def test_speculation_is_supported_only_when_asked_for(ask):
    q, (kind, _), _ = POSITIVE["tagged_guess"]
    answer = "沈兰说：“据我推测，文保员以前是霜叶的主人。”"
    assert citations(ask(q, [kind, answer])) == [answer]
    assert not citations(ask(q.replace("猜测", "说"), [kind, answer]))


def test_action_without_a_new_subject_can_precede_speech(ask):
    q, _, _ = POSITIVE["address"]
    lines = ["周岚抬头，安静地看着记者，轻声说道：“巡展每次持续七天。”"]
    assert citations(ask(q, lines)) == lines


@pytest.mark.parametrize("category", ["青雀是一种古老的乐器。", "青雀，这件乐器曾经风靡一时。"])
def test_qualified_kind_still_requires_its_actual_label(ask, category):
    q, (owner, _), _ = POSITIVE["declaration"]
    assert citations(ask(q, [owner, category])) == [owner]
    assert not citations(ask(q, [owner, category.replace("青雀", "玄鸟")]))
    assert not citations(ask(q, [owner, category.replace("乐器", "乐器架")]))


def test_distant_classification_uses_a_literal_source_and_no_extra_selection(ask):
    q, (owner, explicit), _ = POSITIVE["declaration"]
    distractors = [f"第{i}章 校对\n季青第{i}次问别人乐器的分类。" for i in range(1, 34)]
    local = ask(q, [explicit, *distractors, owner], selected="季青")
    assert len(local["steps"]) == 1 and citations(local) == [owner]
    # The paraphrase lacks the overlapping classifier. The record drops
    # out of the first page and must be fetched through the actual item.
    category = "青雀属于乐器。"
    lines = [category, *distractors, owner]
    result = ask(q, lines, selected="季青")
    assert citations(result) == [owner]
    first, follow = result["steps"]
    assert follow["source"] in first["ids"] and follow["ids"]

    async def plan(payload):
        if not payload["observations"]:
            return {"tool": "search"}
        if len(payload["observations"]) == 1:
            eid = next(k for k, v in payload["evidence"].items() if v == owner)
            return {"tool": "search", "source": eid, "term": "青雀"}
        return {"tool": "finish"}

    async def choose(payload):
        assert [payload["evidence"][i] for i in payload["joint_candidates"]["G1"]] == [
            category,
            owner,
        ]
        assert sum(map(len, payload["evidence"].values())) <= MAX_CHARS
        return {"status": "EVIDENCE", "items": [{"kind": "QUOTE", "id": "G1"}]}

    model = SimpleNamespace(ready=True, plan=plan, choose=choose)
    result = ask(q, lines, selected="季青", model=model)
    assert result["engine"] == "model" and citations(result) == [owner]
    assert not citations(ask(q, lines[1:], selected="季青", hidden=category))


def test_partial_dropped_quote_must_not_be_an_answer(tmp_path):
    q, (kind, statement), _ = POSITIVE["ownership"]
    visible = kind + "\n" + statement.rstrip("。”") + "！…"
    body = visible + "\n下一段还没读到。\n"
    db = Store(tmp_path, "rules")
    try:
        key = db.add("report.txt", body.encode())["id"]
        rev = 0
        for end, ok in [(len(visible), False), (len(visible) + 1, True), (len(visible), False)]:
            rev = db.progress(key, Change(revision=rev, cursor=end, confirm=True))["revision"]
            out = asyncio.run(ReadingAgent(db).run(key, rev, None, q))
            assert bool(out["items"]) == ok
            assert all(item["end"] <= end for item in out["items"])
    finally:
        db.db.close()


# Reuse the same predicates across unrelated vocabularies. Each case changes
# the evidence rather than the question for its negative control.

DOMAIN = [
    ("林澜", "裴霁", "器乐师", "古琴", "鸣泉", "浮玉", "晨练", "九", "分钟"),
    ("钟衡", "方鹿", "邮递员", "邮票", "白帆", "初夏", "巡回展", "三", "周"),
    ("简棠", "聂文", "领航员", "游艇", "北斗", "夜雪", "航班", "七", "小时"),
    ("蓝森", "梅稼", "策展人", "版画", "临江", "千屿", "艺术节", "十", "天"),
    ("石锦", "侯宁", "雕塑家", "铜雕", "暖意", "雪松", "比赛", "四", "小时"),
    ("贾玫", "莫蓝", "校对员", "古籍", "飞石", "青峦", "集训", "两", "个月"),
]


def variants(domain):
    s, t, owner, kind, x, y, topic, n, unit = domain
    q = f"{s}说{topic}每次持续多少{unit}？"
    turn = f"「{s}，{topic}每次持续多少{unit}？」"
    yield (
        "directed",
        q,
        [turn, f"「{topic}每次持续{n}{unit}。」她回答道。"],
        [1],
        [turn, f"「{topic}每次持续{n}{unit}。」{t}回答道。"],
    )
    yield (
        "ellipsis",
        q,
        [turn, f"「{n}{unit}。」"],
        [0, 1],
        [f"「{s}，{topic}每次停办多少{unit}？」", f"「{n}{unit}。」"],
    )
    yield (
        "continuation",
        q,
        [f"{s}说：“我负责{topic}。”", f"她继续说道：“{topic}每次持续{n}{unit}。”"],
        [1],
        [
            f"{s}说：“我负责{topic}。”",
            "台下来了一位观众。",
            f"她继续说道：“{topic}每次持续{n}{unit}。”",
        ],
    )
    yield (
        "duration",
        f"据{s}的介绍，{topic}一般会持续多久？",
        [f"“{topic}一般会持续{n}{unit}。”{s}轻声说。"],
        [0],
        [f"“{topic}一般会持续{n}{unit}。”{t}轻声说。"],
    )
    q = f"{owner}曾经拥有什么{kind}？"
    a = f"{owner}曾经拥有{x}。"
    b = f"{x}属于{kind}。"
    yield "type_after", q, [a, b], [0], [a, b.replace(x, y)]
    yield "type_before", q, [b, a], [1], [b, f"{owner}曾经打算拥有{x}。"]
    yield (
        "title_quoted",
        q,
        [f"{owner}曾经拥有“{x}”。", f"“{x}”是{kind}的一种。"],
        [0],
        [f"{owner}曾经拥有“{x}”。", f"“{x}”并不是一种{kind}。"],
    )
    query = f"{s}怀疑{owner}以前持有哪种{kind}？"
    act = f"“{owner}当年也许是{x}的主人。”{s}低声说道。"
    yield "reported", query, [b, act], [1], [b, act.replace(s, t)]
    yield (
        "ownership_chain",
        query,
        [b, f"“{s}，{owner}以前持有哪种{kind}？”", f"“他曾经可能是{x}的主人。”她回答。"],
        [1, 2],
        [b, f"“{s}，{owner}以前持有哪种{kind}？”", f"“他曾经可能是{y}的主人。”她回答。"],
    )
    yield (
        "two_objects",
        q,
        [a, b, f"{y}是一件工具。"],
        [0],
        [a, b, f"{owner}曾经拥有{y}。", f"{y}也属于{kind}。"],
    )
    yield "deny", q, [a, b], [0], [a, b, f"{x}不属于{kind}。"]
    yield "partial", q, [b, a], [1], [a, f"{x}摆在{kind}旁边。"]


@pytest.mark.parametrize("domain", DOMAIN, ids=[v[3] for v in DOMAIN])
def test_vocabulary_transfer(ask, domain):
    for kind, q, positive, want, negative in variants(domain):
        answer = ask(q, positive)
        assert citations(answer) == [positive[i] for i in want], kind
        assert not citations(ask(q, negative, hidden="\n".join(positive))), kind


def test_two_possessions_in_one_quote_are_still_ambiguous(ask):
    q, _, _ = POSITIVE["declaration"]
    lines = ["青雀是一件乐器。小荷也属于乐器。", "季青拥有青雀。季青拥有小荷。"]
    assert not citations(ask(q, lines))


def test_classification_is_not_inferred_from_a_shared_suffix(ask):
    q = "钟辰曾经持有哪种乐器？"
    lines = ["钟辰以前是秋水琴的主人。", "秋水琴和其他藏品都放进了柜子。"]
    assert not citations(ask(q, lines))
    assert citations(ask(q, lines + ["秋水琴属于乐器。"])) == lines[:1]


@pytest.mark.parametrize("noise, selected", [(3, None), (18, None), (18, "钟珊"), (18, "领队")])
def test_follow_an_elliptical_answer_to_its_distant_type(ask, noise, selected):
    question = "钟珊推测领队曾经拥有什么乐器？"
    kind = "澄江属于乐器。"
    prompt = "“钟珊，领队曾经拥有什么乐器？”"
    reply = "“他以前可能是澄江的主人。”她回答。"
    extra = [f"第{i + 1}章 讨论\n领队曾经让钟珊读过第{i + 1}本乐器教材。" for i in range(noise)]
    lines = [kind, *extra, prompt, reply]
    out = ask(question, lines, selected=selected)
    assert citations(out) == [prompt, reply]
    root, answer, check = out["steps"]
    assert answer["source"] in root["ids"] and check["source"] in answer["ids"]
    # The question and answer are needed even when the item and its
    # type occur together in a different visible chapter.
    assert not citations(ask(question, lines[:-1], selected=selected, hidden=reply + "\n"))
    for barrier in ("门口有人走了过来。", "第三十章 换班"):
        assert not citations(ask(question, [*lines[:-1], barrier, reply], selected=selected))


@pytest.mark.parametrize("selected", [None, "叶青", "冬训"])
@pytest.mark.parametrize("early", [True, False])
def test_follow_a_question_to_a_bare_duration_with_a_full_first_page(ask, selected, early):
    question, (prompt, reply), _ = POSITIVE["brief"]
    noise = [f"第{i + 1}章 往事\n冬训的计划叶青已经看过{i + 1}次。" for i in range(22)]
    lines = [prompt, reply, *noise] if early else [*noise, prompt, reply]
    out = ask(question, lines, selected=selected)
    assert citations(out) == [prompt, reply]
    root, answer = out["steps"]
    assert answer["source"] in root["ids"]
    assert not citations(ask(question, [*noise, prompt], selected=selected, hidden=reply))
    interrupted = [*noise, prompt, "陈川走上台来。", reply]
    assert not citations(ask(question, interrupted, selected=selected))


def test_model_cannot_skip_the_question_before_following_an_ellipsis(ask):
    q = "邵可说顾平曾经持有哪种藏品？"
    lead = "“邵可，顾平曾经持有哪种藏品？”"
    response = "“他曾经持有绿舟。”她回答。"
    kind = "绿舟是一件藏品。"
    seen = []

    async def choose(payload):
        group = payload["joint_candidates"]["G1"]
        seen.append([payload["evidence"][eid] for eid in group])
        return {"status": "EVIDENCE", "items": [{"kind": "QUOTE", "id": eid} for eid in group[1:]]}

    model = SimpleNamespace(ready=True, choose=choose)
    r = ask(q, [lead, response, kind], model=model)
    assert seen == [[lead, response, kind]]
    assert r["engine"] == "model" and not r["items"]
