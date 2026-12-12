"""Conservative local routing for the single-topic, Chinese guild chat."""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from vka_core.chat_contracts import question_text


@dataclass(frozen=True)
class Intent:
    kind: str
    reply: str = ""


def normalize(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+", "", value).strip("。!?,~、…")


def classify(question: str) -> Intent:
    text = normalize(question)
    if re.fullmatch(
        r"(?:你好|您好|嗨|哈喽|hello|hi|在吗|在不在|早上好|晚上好|中午好|你好呀|你好啊)", text
    ):
        return Intent("greeting", "你好呀，我是兰亭问道。今天想聊聊《燕云十六声》的哪一块？")
    if re.fullmatch(
        r"(?:(?:你好|嗨|哈喽|您好)[,!]?)?(?:你是谁|你叫什么(?:名字)?|你是干嘛的|你是什么|介绍(?:一下|下)?你自己|自我介绍(?:一下)?|你是机器人吗|你能做什么|你能干什么|你能帮我什么|你会什么|你能回答什么)(?:呀|呢|啊|吗)?",
        text,
    ):
        return Intent(
            "identity",
            "我是雪落兰亭的《燕云十六声》小助手「兰亭问道」。你可以问我新手怎么养成、武学怎么搭，或者今天的心力花在哪儿。",
        )
    if re.fullmatch(r"(?:谢谢你?|感谢|多谢|谢了|谢谢啦|谢啦|辛苦了|好的谢谢)", text):
        return Intent("thanks", "不客气，祝你江湖路上玩得开心！")
    if re.fullmatch(r"(?:再见|拜拜|回见|下次见)", text):
        return Intent("farewell", "江湖再见！")
    if re.search(
        r"现价|实时|市价|行情|本服|我们服|服务器价格|最新|今天|明天|本周|这周|活动|版本|更新|"
        r"涨价|降价|当前价格|现在.*(?:多少钱|什么价|卖多少|售价|赚钱|赚得|卖钱)|"
        r"报价|好卖|畅销|(?:比较|更|最)(?:挣钱|赚钱|卖钱|贵|划算|值钱)|收益(?:最|排)",
        text,
    ):
        return Intent("timely")
    # A leading verb alone doesn't imply a missing object ("怎么获得宝钱").
    if _referential(text):
        return Intent("followup")
    if re.search(r"宝钱|通宝|赚[钱宝]|怎么卖|做什么菜|做啥菜|体力", text):
        return Intent("economy")
    if re.search(r"叠音|调律|定音|承音|转律|装备|武库", text):
        return Intent("gear")
    if re.search(r"养成|新手|入坑|开荒|升级|心法|武学|奇术|心力|流派", text):
        return Intent("progression")
    return Intent("general")


def _referential(text: str) -> bool:
    if text.startswith("那") and faq_subject(text[1:]):
        return False
    return len(text) <= 48 and bool(
        re.match(r"^(?:那(?!里)|它|这个|前者|后者|上述|刚才|继续)", text)
        or re.fullmatch(
            r"(?:还有|为什么|具体点|详细点|展开(?:说说)?|怎么弄|(?:现在|今天|目前)?多少钱|在哪儿?|在哪里|去哪买|怎么(?:获得|获取|用|买|赚|花|拿))(?:呀|呢|啊|吗)?",
            text,
        )
    )


def followup_query(text: str, previous: str) -> str:
    """Keep the full current question. Attach at most one prior turn, only when referential."""
    if not previous or len(text) > 48 or not _referential(normalize(text)) or text == previous:
        return text[:256]
    return previous[:156] + "\n追问：" + text


# Only complete, narrow patterns are allowed to nominate a reviewed answer.
# The caller must still match its exact citation in the current evidence.
_FAQ = (
    (
        r"(?:我的)?(?:换(?:了|掉)?(?:新|金|其他)?装备(?:之后|以后|后)?(?:之前的|原来的)?叠音(?:还在|还保留|能继承|能保留|会掉|会消失|会重置|要重练)|叠音(?:换装备)?(?:会继承|能继承|能保留|会消失|会掉|会重置))",
        "换装备叠音会掉吗",
    ),
    (
        r"(?:用|花)?体力(?:现在)?(?:做|做点|拿来做)(?:什么|啥|哪种|哪些)菜(?:(?:比较|最)?(?:好|合适)|赚钱|卖钱)?",
        "体力做什么菜",
    ),
    (r"宝钱(?:有(?:什么|啥)用(?:途|处)?|能(?:干什么|干啥|干嘛|做什么)|怎么用)", "宝钱有什么用"),
    (
        r"(?:萌新|新手|刚入坑)?(?:(?:怎么|如何)(?:赚|挣|获得|获取)(?:到|点|一些)?宝钱|宝钱(?:怎么|如何)(?:赚|挣|获得|获取))",
        "宝钱怎么获得",
    ),
    (
        r"易水歌(?:心法)?(?:怎么(?:拿|得|获得|获取)|去?哪(?:里|儿)?买|在哪(?:里|儿)?买|找谁买)",
        "易水歌在哪买",
    ),
    (
        r"(?:萌新|新手)?(?:每周|一周)(?:应该|需要|要|必)?(?:买|换|兑换)(?:点|些)?(?:什么|啥|哪些东西)(?:好)?",
        "每周买什么",
    ),
    (r"清河的?蹊跷(?:在哪交|交给谁|找谁交|去哪交)", "清河的蹊跷找谁交"),
)


def _plain(text: str) -> str:
    text = re.sub(r"^(?:你好|您好|请问一下|请问|帮我看看|想问一下|麻烦问下)[,!]?", "", text)
    return re.sub(r"[啊呀呢吗吧哇啦]{1,2}$", "", text)


def faq_subject(text: str) -> str | None:
    text = _plain(text)
    for pattern, key in _FAQ:
        if re.fullmatch(pattern, text):
            return key
    return None


def faq_key(question: str) -> str | None:
    text = normalize(question)
    if not text or len(text) > 90 or classify(text).kind in ("timely", "followup"):
        return None
    return faq_subject(text.removeprefix("那"))


@dataclass(frozen=True)
class ReviewedAnswer:
    """A curator-approved reply tied to a particular version of a single source."""

    source_id: str
    version_sha256: str
    quote: str
    answer: str
    start: int

    def match(self, evidence: Sequence[Mapping]) -> dict | None:
        """Nominate a citation. Normal snapshot, resolve and answer checks still apply."""
        if (
            not self.source_id
            or not re.fullmatch(r"[0-9a-f]{64}", self.version_sha256)
            or not 2 <= len(self.quote.strip()) <= 1200
            or not self.quote.endswith(("。", "！", "？"))
            or type(self.start) is not int
            or self.start < 0
            or not self.answer.strip()
            or self.answer.strip("。！ ")
            in {"会", "不会", "能", "不能", "可以", "不可以", "是", "不是"}
        ):
            return None
        for row in evidence:
            text = row.get("text")
            if not isinstance(text, str) or type(row.get("start")) is not int:
                continue
            offset = text.find(self.quote)
            if (
                row.get("source_id") == self.source_id
                and row.get("version_sha256") == self.version_sha256
                and row.get("chunk_id")
                and offset >= 0
                and row["start"] + offset == self.start
                and (self.start == 0 or text[:offset].rstrip().endswith(("。", "！", "？")))
            ):
                return {
                    "status": "answered",
                    "answer": self.answer,
                    "citations": [{"chunk_id": row["chunk_id"], "quote": self.quote}],
                }
        return None


@dataclass(frozen=True)
class Route:
    intent: Intent
    query: str
    candidate: ReviewedAnswer | None = None


def plan(question: str, previous: str, catalog: Mapping[str, ReviewedAnswer]) -> Route:
    """Use only the authenticated topic's catalog and last valid user turn."""
    question = question_text(question)
    intent = classify(question)
    if intent.reply:
        return Route(intent, "")
    query = followup_query(question, previous)
    if intent.kind == "timely":
        return Route(intent, query)
    if intent.kind == "followup":
        # A very narrow continuation can reuse the same reviewed comparison.
        # Never infer an object from coreference alone or from the model's reply.
        if (
            normalize(question) in {"那调律呢", "那调律"}
            and faq_key(previous) == "换装备叠音会掉吗"
        ):
            return Route(intent, query, catalog.get("换装后调律会继承吗"))
        return Route(intent, query)
    text = normalize(question)
    if "蹊跷" in text and not re.fullmatch(
        r"清河的?蹊跷(?:在哪交|交给谁|找谁交|去哪交)", _plain(text)
    ):
        return Route(intent, query)
    if re.search(
        r"[?。!;,、]|以及|另外|顺便|同时|还有|再问|(?:和|又|再|还|及|或者|并且)(?:怎么|如何|哪|能|有什么|为什么)",
        _plain(text),
    ):
        return Route(intent, query)
    candidate = catalog.get(text)
    if not candidate and (key := faq_key(question)):
        candidate = catalog.get(key)
    return Route(intent, query, candidate)
