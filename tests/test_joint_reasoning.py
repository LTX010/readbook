"""Independent narratives for semantic joins inside the existing candidate pool."""

import asyncio
from types import SimpleNamespace

import pytest

from backend.agent import ReadingAgent
from backend.main import Change
from backend.planning import Span
from backend.storage import Store

# Each tuple is a question, a complete proof and an alternative last record.
# The alternatives retain topical overlap while changing one obligation.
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


LURES = [
    (
        "alt_owner",
        "那位领航员的全名叫什么？",
        ["“那位领航员的全名是什么？”", "“隔壁作家名叫邵然。”"],
    ),
    ("guess", "那位领航员的全名叫什么？", ["“那位领航员的全名是什么？”", "“我估计她名叫邵然。”"]),
    (
        "intro_other",
        "那位领航员的全名叫什么？",
        ["“那位领航员到哪了？水手的全名叫什么？”", "“她名叫邵然。”"],
    ),
    ("two", "那位领航员的全名叫什么？", ["“那位领航员和水手的全名是什么？”", "“她名叫邵然。”"]),
    ("speaker", "孙平说剧院每场要留出几个座位？", ["孙平劝陈玲说：“剧院每场要留出六个座位。”"]),
    ("did_not", "孙平说剧院每场要留出几个座位？", ["孙平从未说：“剧院每场要留出六个座位。”"]),
    (
        "age_other",
        "方莹这位领队的工龄是几年？",
        ["带队的是方莹，司机名叫张鸣。", "这位领队的工龄是八年。"],
    ),
    ("age_role", "方莹这位领队的工龄是几年？", ["司机是方莹。", "这位领队的工龄是八年。"]),
    ("worker", "纪兰推测吴凡以前有哪种职业？", ["纪兰低声说：“吴凡以前应该做过木匠的衣服。”"]),
    (
        "item_gap",
        "林浩对药箱的猜测与打开后所见一致吗？",
        ["林浩猜测药箱里装着纱布。", "药箱里只有纱布的话就轻了。"],
    ),
    (
        "two_boxes",
        "林浩对药箱的猜测与打开后所见一致吗？",
        ["林浩猜测药箱里装着纱布。", "药箱里有可能装着消毒液。"],
    ),
    (
        "twin_role",
        "保管员收到谁寄的图册，放在展厅哪里？",
        [
            "保管员张玲。",
            "当日送货的人是保管员郭莹。",
            "路成把图册寄给郭莹。",
            "郭莹把图册带到了西侧展厅，放在玻璃柜内。",
        ],
    ),
    (
        "twin_item",
        "样册经谁转交到了阮梅手里？",
        [
            "金星把样册交给邵静。",
            "邵静把样册交给阮梅。",
            "夏雨把样册交给贺洁。",
            "贺洁把样册交给阮梅。",
        ],
    ),
    ("inverse", "样册经谁转交到了阮梅手里？", ["金星把样册交给邵静。", "邵静把样册转交给了金星。"]),
    ("ambig_alias", "画帆船的岚山是谁的笔名？", ["陈悦的笔名是岚山。", "岚山收到一张帆船照片。"]),
    (
        "conflicting_alias",
        "画帆船的岚山是谁的笔名？",
        ["陈悦的笔名是岚山。", "文涛的笔名是岚山。", "岚山画了一幅帆船。"],
    ),
    (
        "new_actor",
        "管理员是亲眼见到乘客离开的吗？",
        ["管理员说：“天气不错。” 门卫听说乘客离开了。"],
    ),
    (
        "new_source",
        "管理员是亲眼见到乘客离开的吗？",
        ["管理员说：“乘客刚刚离开。我听说售票员要请假。”"],
    ),
    ("unrelated", "关于画家写信的消息是什么性质？", ["传言那封信出自一名画家的学生。"]),
    ("different_predicate", "关于画家写信的消息是什么性质？", ["传言画家写的书信封套很精美。"]),
    ("qual", "雷云说站台每趟会停几辆车？", ["雷云说：“站台每趟会停两辆车厢太长的火车。”"]),
    (
        "hidden_first",
        "日志和巡检单对首次运转时间的记载有什么矛盾？",
        ["日志注明水泵最后一次运转在上午九点。", "水泵巡检单却写着当日十点还有一次试运行。"],
    ),
    (
        "clock_topic",
        "日志和巡检单对最后运转时间的记载有什么矛盾？",
        [
            "日志注明水泵最后一次运转失常，班车上午九点出发。",
            "水泵巡检单却写着当日十点还有一次试运行。",
        ],
    ),
    (
        "source_swapped",
        "日志和巡检单对最后运转时间的记载有什么矛盾？",
        ["日志注明水泵最后一次运转在上午九点。", "水泵巡检单却写着电机当日十点还有一次试运行。"],
    ),
    (
        "cross_gap",
        "从演出开始到首次暂停过了几分钟？",
        [
            "节目单注明23:45开始演出。",
            "当晚演出准时开始。",
            "第二场比赛也开始了。",
            "午夜过后八分钟，这是当晚第一次暂停。",
        ],
    ),
    (
        "denial_reversed",
        "关于开门的传闻和门卫的表态能互相印证吗？",
        ["有人听说仓库门曾被打开过。门卫家里没人承认。"],
    ),
    ("witness", "关于画家写信的消息是什么性质？", ["传言画家写一封信就需要整整一天。"]),
    (
        "separate_people",
        "收据经梅英的手，从谁那里传到了谁那里？",
        ["金辉把旧收据交给梅英。", "梅英把旧收据转交给王书。"],
    ),
    ("spec", "方莹这位领队的工龄是几年？", ["带队的是方莹。", "这位领队的工龄应该是八年。"]),
    (
        "two_actions",
        "她把它放在讲台上，她和它分别指谁和什么？",
        ["童悦拿起信封又接过讲义。", "她把它放在讲台上。"],
    ),
    ("two_units", "参观团分成几批，每批有几位？", ["参观团分成四批。合唱团也来了，每批有十位。"]),
    (
        "pronoun_object",
        "他把它藏进木柜，他和它各指谁或什么？",
        ["严东接住那个。", "他把它藏进木柜。"],
    ),
    (
        "job_mismatch",
        "唐林这位画家的师龄是几年？",
        ["展览的策划人是唐林。", "这位画家的师龄是九年。"],
    ),
    (
        "missing_roster",
        "张秋以前教过哪位联赛对手游泳？",
        ["张秋曾经教贺杰游泳，后来两人不在同一支队。"],
    ),
    (
        "missing_attribution",
        "据说轻风这个名字是谁用的，谁把它写在信上？",
        ["杨婷说：“我常用轻风这个名字。”", "李同把轻风这个名字写在信上。"],
    ),
    ("wrong_field", "尹冰这位舞者的工龄是几年？", ["舞者是尹冰。", "这位舞者在县城住了六年。"]),
    (
        "wrong_fact",
        "张枫对笔筒的猜测与检查结果相符吗？",
        ["张枫猜测笔筒里藏着纸条。", "赵柳猜测笔筒里藏着一枚旧币。"],
    ),
    ("bad_alias", "借画册的暮雪是谁的笔名？", ["唐宁的笔名是暮雪。", "暮雪借给王会一本画册。"]),
    ("changed_reply", "黎山的本名是什么？", ["“黎山的本名叫什么？”", "“她的本名是王雨吗？”"]),
    ("missing_name", "海风的全名是什么？", ["“海风的全名叫什么？”", "“名字叫做某人。”"]),
    (
        "second_party",
        "傅春说街区每周要预留几个展位？",
        ["“街区每周要预留五个展位。”林海说。", "傅春说：“有五个。”"],
    ),
    ("speculative_unit", "据说李广几岁学会写字？", ["同伴说：“李广七岁学会写字。”"]),
    ("wording", "简禾推测计雨过去有哪种职业？", ["简禾说：“计雨当年应该替王离当过邮差。”"]),
    ("denial", "苏霖说会场每排要留出几个座位？", ["苏霖说：“会场每排不用留出两个座位。”"]),
    ("witness_only", "管理员是亲眼见到乘客离开的吗？", ["我听说管理员说：“乘客应该在这里。”"]),
    (
        "hypothetical",
        "韩童对木匣的猜测和打开后所见一致吗？",
        ["韩童说：“木匣里只有玻璃。”", "木匣里只有珠子。"],
    ),
    (
        "unknowns",
        "关于开门的传闻和守卫的表态能互相印证吗？",
        ["有人听说饭店开门了。", "另一位守卫说：“没听懂。”"],
    ),
    (
        "intervening",
        "姜明对小盒的猜测和检查结果相符吗？",
        ["卫明拿起小盒。", "周翔接过皮包。", "姜明说：“我猜这是乐谱。”", "小盒里只有橡皮。"],
    ),
    (
        "mixed",
        "郭星对纸袋的猜测和检查结果相符吗？",
        ["卫明拿起纸袋和图册。", "郭星说：“我猜这是乐谱。”", "纸袋里只有橡皮。"],
    ),
    (
        "condition",
        "李同说礼堂每次要留出几个座位？",
        ["李同说：“如果礼堂每次要留出三个座位，就得增派人手。”"],
    ),
    (
        "competitors",
        "张秋以前教过哪位联赛对手游泳？",
        ["联赛的两位选手是张秋和魏明。", "张秋曾经教贺杰游泳。"],
    ),
    (
        "mixed_time",
        "日志和巡检单对最后运转时间的记载有什么矛盾？",
        [
            "日志注明水泵最后一次运转在上午九点。",
            "水泵巡检单却写着当日十点还有一次试运行。",
            "日志注明电机最后一次运转在下午两点。",
            "电机巡检单却写着当日下午三点还有一次试运行。",
        ],
    ),
]


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path, "rules")
    try:
        yield db
    finally:
        db.db.close()


def ask(store, lines, question, *, model=None, selection=None, hidden=""):
    body = "\n".join(lines) + "\n"
    key = store.add("test.txt", (body + hidden).encode())["id"]
    rev = store.progress(key, Change(revision=0, cursor=len(body), confirm=True))["revision"]
    sel = None
    if selection:
        start = body.index(selection)
        sel = Span(start, start + len(selection))
    return asyncio.run(ReadingAgent(store, model).run(key, rev, sel, question))


@pytest.mark.parametrize("case", CASES, ids=[r[0] for r in CASES])
def test_complete_proof(store, complete_pool, case):
    _, q, lines, _ = case
    out = ask(store, lines, q)
    assert [x["text"] for x in out["items"]] == lines


@pytest.mark.parametrize("case", CASES, ids=[r[0] for r in CASES])
def test_near_miss_or_missing_citation_is_insufficient(store, complete_pool, case):
    _, q, lines, bad = case
    for i in range(len(lines)):
        texts = lines.copy()
        texts[i] = bad if i == len(lines) - 1 else "小镇的街道空无一人。"
        out = ask(store, texts, q, hidden="\n".join(lines))
        assert out["status"] == "INSUFFICIENT", (i, out["items"])


# Exercise the selector in isolation even for questions where lexical search
# cannot recover the unnamed antecedent. All records are original and visible.
@pytest.fixture
def complete_pool(monkeypatch):
    from backend.agent import ReadingTools
    from backend.text import search_passages

    def visible(self, *args, **kwargs):
        text = self.prefix.text
        return search_passages(text, 0, len(text))

    monkeypatch.setattr(ReadingTools, "search", visible)


@pytest.mark.parametrize("case", CASES, ids=[r[0] for r in CASES])
def test_real_search_includes_only_supported_results(store, case):
    _, q, lines, _ = case
    out = ask(store, lines, q)
    assert [x["text"] for x in out["items"]] == lines


@pytest.mark.parametrize("case", [r for r in CASES if len(r[2]) > 1], ids=lambda r: r[0])
def test_model_can_select_the_complete_group_only(store, complete_pool, case):
    _, q, lines, _ = case
    seen = []

    async def choose(payload):
        seen.append(payload)
        assert payload["question"] == q
        group = payload["joint_candidates"]["G1"]
        assert [payload["evidence"][key] for key in group] == lines
        status = "EVIDENCE" if len(seen) < 3 else "INSUFFICIENT"
        ids = (["G1"] if len(seen) == 1 else group[:-1]) if status == "EVIDENCE" else []
        return {"status": status, "items": [{"id": key, "kind": "QUOTE"} for key in ids]}

    model = SimpleNamespace(ready=True, choose=choose)
    for want in (lines, [], []):
        result = ask(store, lines, q, model=model, hidden="第四章 未读\n无关补充。\n")
        assert result["engine"] == "model"
        assert [v["text"] for v in result["items"]] == want
    assert len(seen) == 3


@pytest.mark.parametrize(
    "q,story",
    [
        ("那位领航员的全名叫什么？", "“那位领航员的全名是什么？”\n第四章 返程\n“她名叫邵然。”"),
        (
            "那位领航员的全名叫什么？",
            "“那位领航员的全名是什么？”\n“她名叫邵然。”\n“那位领航员的全名是什么？”\n“她名叫方原。”",
        ),
        ("那位领航员的全名叫什么？", "“那位领航员的全名是什么？”\n“她名叫谁我也不知道。”"),
        (
            "他把它藏进木柜，他和它各指谁或什么？",
            "严东接住包裹。\n突然有人喊他。\n他把它藏进木柜。",
        ),
        ("他把它藏进木柜，他和它各指谁或什么？", "严东和周羽接住包裹。\n他把它藏进木柜。"),
        ("他把它藏进木柜，他和它各指谁或什么？", "严东接住包裹和纸条。\n他把它藏进木柜。"),
        ("他把它藏进木柜，他和它各指谁或什么？", "严东接住包裹。\n她把它藏进木柜。"),
        ("他把它藏进木柜，他和它各指谁或什么？", "严东接住包裹。\n他没有把它藏进木柜。"),
        (
            "保管员收到谁寄的图册，放在展厅哪里？",
            "送货人是保管员郭莹。\n路成把图册寄给郭莹。\n吴娜把图册带到了西侧展厅，放在玻璃柜内。",
        ),
        (
            "保管员收到谁寄的图册，放在展厅哪里？",
            "送货人是保管员郭莹。\n路成把图册借给郭莹。\n郭莹把图册带到了西侧展厅，放在玻璃柜内。",
        ),
        (
            "保管员收到谁寄的图册，放在展厅哪里？",
            "送货人是保管员郭莹。\n路成把图册寄给郭莹。\n郭莹把图册带到了西侧仓库，放在玻璃柜内。",
        ),
        (
            "保管员收到谁寄的图册，放在展厅哪里？",
            "送货人是保管员郭莹。\n郭莹把图册带到了西侧展厅，放在玻璃柜内。\n路成把图册寄给郭莹。",
        ),
        ("样册经谁转交到了阮梅手里？", "金星把样册交给邵静。\n金星把样册转交给了阮梅。"),
        (
            "样册经谁转交到了阮梅手里？",
            "金星把样册交给邵静。\n邵静把样册转交给了阮梅。\n马晨把样册交给吕越。\n吕越把样册交给阮梅。",
        ),
        ("样册经谁转交到了阮梅手里？", "据说金星把样册交给邵静。\n邵静把样册转交给了阮梅。"),
        ("谁把乐谱借给姜璐？", "李达把乐谱还给姜璐。"),
        ("管理员是亲眼见到乘客离开的吗？", "管理员说：“我听说售票员离开了。”乘客随后离开。"),
        ("管理员是亲眼见到乘客离开的吗？", "管理员说：“我听说乘客没离开。”"),
        ("据说方舟几岁时学会游泳？", "据说方舟七岁就学会了滑雪。后来方舟学会了游泳。"),
        (
            "关于开门的传闻和门卫的表态能互相印证吗？",
            "有人听说仓库门曾被打开过。门卫确认今天天气晴朗。",
        ),
        (
            "日志和巡检单对最后运转时间的记载有什么矛盾？",
            "日志注明水泵最后一次运转在上午九点。\n水泵巡检单注明当日十点更换了电线。",
        ),
        (
            "日志和巡检单对最后运转时间的记载有什么矛盾？",
            "日志注明水泵最后一次运转在上午九点。\n巡检单注明水泵漏水，十点电机试运行。",
        ),
        (
            "从演出开始到首次暂停过了几分钟？",
            "节目单注明23:45开始演出。\n当晚演出准时开始。\n第四章 另一天\n午夜过后八分钟，这是当晚第一次暂停。",
        ),
        (
            "从演出开始到首次暂停过了几分钟？",
            "节目单注明23:45开始演出。\n当晚演出推迟了十分钟。\n午夜过后八分钟，这是当晚第一次暂停。",
        ),
        ("罗琳以前教过哪位选手游泳？", "罗琳没有教选手丁原游泳。"),
        ("罗琳以前教过哪位选手游泳？", "传闻罗琳曾经教选手丁原游泳。"),
        ("罗琳以前教过哪位选手游泳？", "罗琳教选手丁原游泳。\n罗琳教选手陈曼游泳。"),
        (
            "夜校的课程分为几期，每期需要几天？",
            "夜校的课程共分为三期。\n日校开课。\n每期需要七天。",
        ),
    ],
)
def test_incompatible_evidence_cannot_be_joined(store, complete_pool, q, story):
    assert not ask(store, story.splitlines(), q)["items"]


@pytest.mark.parametrize("case", LURES, ids=[r[0] for r in LURES])
def test_distractors_with_every_keyword(store, case):
    _, question, lines = case
    result = ask(store, lines, question)
    assert result["status"] == "INSUFFICIENT", result["items"]


QUALIFIED = [
    (
        "张秋以前教过哪位联赛对手游泳？",
        ["联赛的两位选手是张秋和贺杰。", "张秋曾经教贺杰游泳，后来两人不在同一支队。"],
    ),
    (
        "方晴对信封的猜测与检查结果相符吗？",
        [
            "童华从角落拿起信封。她把它放在门边。",
            "方晴说：“也许这是稿费。”",
            "信封里没有钱，只有一张名片。",
        ],
    ),
]


@pytest.mark.parametrize("q,lines", QUALIFIED)
def test_context_must_participate_in_model_selection(store, complete_pool, q, lines):
    # The first record only disambiguates the rest. It remains obligatory for
    # the model even when it does not directly answer the question.
    assert [x["text"] for x in ask(store, lines, q)["items"]] == lines[1:]
    assert not ask(store, lines[1:], q)["items"]

    async def plan(payload):
        return {"tool": "finish" if payload["observations"] else "search"}

    async def choose(payload):
        group = payload["joint_candidates"]["G1"]
        assert [payload["evidence"][k] for k in group] == lines
        ids = ["G1"] if complete else group[1:]
        return {"status": "EVIDENCE", "items": [{"kind": "QUOTE", "id": key} for key in ids]}

    model = SimpleNamespace(ready=True, plan=plan, choose=choose)
    for complete in (True, False):
        r = ask(store, lines, q, model=model)
        assert r["engine"] == "model"
        assert [x["text"] for x in r["items"]] == (lines[1:] if complete else [])


def test_time_comparison_requires_the_matching_event(store, complete_pool):
    lines = [
        "流程表写着晚上八点开幕式开始。",
        "当晚开幕式按时开始。",
        "嘉宾走上了舞台。",
        "晚上九点，这是当晚首次暂停。",
    ]
    q = "从开幕式开始到首次暂停用了几分钟？"
    assert [i["text"] for i in ask(store, lines, q)["items"]] == [lines[0], lines[1], lines[3]]
    for text in ("第二场比赛开始了。", "翌日，嘉宾上台。", "中场时节目已中断。"):
        lines[2] = text
        assert not ask(store, lines, q)["items"]


def test_selected_topic_is_not_replaced_by_unrelated_proof(store, complete_pool):
    lines = ["监票人是姚英。", "“那位领航员的全名是什么？”", "“她名叫邵然。”"]
    q = "那位领航员的全名叫什么？"
    assert not ask(store, lines, q, selection="姚英")["items"]
    assert [i["text"] for i in ask(store, lines, q, selection="领航员")["items"]] == lines[1:]


def test_rewind_drops_context_and_citations(store):
    q = "林洋对包裹的猜想与实际情况一致吗？"
    lines = ["任悦拿起包裹。", "林洋说：“可能这是茶叶。”", "包裹里只有两本书。"]
    body = "\n".join(lines) + "\n"
    key = store.add("parcel.txt", body.encode())["id"]
    revision = 0
    for end, want in [(len(body), lines[1:]), (body.index(lines[2]), []), (len(body), lines[1:])]:
        revision = store.progress(key, Change(revision=revision, cursor=end, confirm=True))[
            "revision"
        ]
        out = asyncio.run(ReadingAgent(store).run(key, revision, None, q))
        assert [i["text"] for i in out["items"]] == want
