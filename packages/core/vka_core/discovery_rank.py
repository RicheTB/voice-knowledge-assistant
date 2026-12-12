"""Offline discovery heuristics. Source kinds are hints, not identity verification."""

import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit

_COMMUNITIES = (
    "reddit.com",
    "tieba.baidu.com",
    "nga.cn",
    "nga.178.com",
    "steamcommunity.com",
    "zhihu.com",
    "taptap.cn",
    "taptap.com",
    "v2ex.com",
    "douban.com",
    "gamer.com.tw",
)
_PROMO = re.compile(
    r"限时(?:优惠|折扣|特惠|抢购)|立即(?:购买|下单|抢购|充值)|点击(?:购买|领取|下单)"
    r"|领券|下单立减|专属(?:优惠|折扣|福利|链接)|下载即送|扫码领取|进群领取|加群领取|点击下方链接|优惠码[:：]|返佣|充值返利|首充双倍"
    r"|(?:使用|输入|我的|领取)(?:优惠码|邀请码|折扣码)|推广链接|本文由.+?赞助"
    r"|\b(?:buy now|shop now|sponsored by|affiliate link|use (?:my )?(?:promo )?code)\b"
)
_LABEL = re.compile(r"^[【\[(]?(?:广告|赞助|推广|商业合作|软广|sponsored|ad)(?:[]】):：|]|$)")
_GENERIC = re.compile(
    r"玩家体验|游戏体验|游玩体验|真实体验|玩家|体验|评测|测评|口碑|评价|讨论|心得"
    r"|官方网站|官方|公告|攻略|更新日志|版本更新|怎么样|如何|\b(?:player|experiences?|reviews?|official)\b"
)


def _normalize(value):
    return unicodedata.normalize("NFKC", value).casefold()


def _terms(topic):
    query = _normalize(topic)
    tokens = re.findall(r"[a-z0-9]+|[一-鿿]+", _GENERIC.sub(" ", query))
    return tokens or query.split()


def _matches(terms, text):
    words = set(re.findall("[a-z0-9]+", text))
    return bool(terms) and all(term in words if term.isascii() else term in text for term in terms)


def _kind(host, path, body):
    if any(host == site or host.endswith("." + site) for site in _COMMUNITIES) or (
        re.search(r"(^|\.)(forum|forums|bbs|community)\.", host)
        or re.search(r"/(forums?|threads?|comments|discussions)/", path)
    ):
        return "community"
    if (
        host.startswith(("official.", "docs.", "support."))
        or host.endswith(".gov.cn")
        or re.search(r"官方(?:网站|公告|发布|文档)|开发团队|official (?:site|website)", body)
        and re.search(r"/(news|announcements?|docs|updates?|official)(/|$)", path)
    ):
        return "official"
    if re.search(r"玩家(?:社区|讨论|交流)|论坛|楼主|回帖|\bforum\b", body):
        return "community"
    return "other"


def _advertised(row, title, body, params):
    flags = ("sponsored", "ad", "is_ad", "is_sponsored", "promoted", "advertisement")
    text = title + " " + body
    discussion = re.search(
        r"广告(?:太多|讨论|分析|乱象|泛滥)|关闭广告|屏蔽广告|吐槽.*广告|"
        r"是不是广告|算软广吗|广告弹窗|too many ads|disable ads",
        text,
    )
    return (
        any(str(row.get(k)).strip().lower() in {"true", "1", "yes"} for k in flags)
        or any(k.lower() in {"aff", "aff_id", "affiliate", "affiliate_id"} for k, _ in params)
        or any(
            k.lower() in {"gclid", "msclkid", "ad_id"}
            or (k.lower() == "utm_medium" and v.lower() in {"cpc", "paid", "ppc", "display"})
            for k, v in params
        )
        or bool(_LABEL.match(title) or _LABEL.match(body))
        or bool(
            re.search(
                r"使用(?:我的)?优惠码|专属(?:链接|折扣)|返佣|本文由.+?赞助|affiliate link", text
            )
        )
        or (not discussion and bool(_PROMO.search(text)))
    )


def rank(topic: str, intent: str, language: str, results: list[dict]) -> list[dict]:
    """Rank stably within status groups, retaining ad evidence across URL duplicates."""
    preferred = {"experience": "community", "facts": "official", "general": None}[intent]
    terms = _terms(topic)
    unique = {}
    for row in results:
        url = (row.get("url") or "").strip()
        try:
            parts = urlsplit(url)
            host = parts.hostname
            port = parts.port
        except ValueError:
            continue
        if parts.scheme not in {"http", "https"} or not host or parts.username is not None:
            continue
        if (parts.scheme, port) in {("http", 80), ("https", 443)}:
            port = None
        params = parse_qsl(parts.query, keep_blank_values=True)
        query = sorted(
            (k, v)
            for k, v in params
            if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "fbclid"}
        )
        key = (host, port, parts.path.rstrip("/"), tuple(query))
        title = (row.get("title") or "").strip()
        content = " ".join((row.get("content") or "").split())
        headline, body = _normalize(title), _normalize(content)
        text = headline + " " + body
        kind = _kind(host, parts.path.lower(), body)
        relevant = _matches(terms, text)
        sample = body or headline
        han = len(re.findall("[一-鿿]", sample))
        latin = len(re.findall("[a-z]+", sample))
        zh = han > 0 and han >= latin
        lang_ok = (
            language == "auto"
            or (language == "zh" and zh)
            or (language == "en" and not zh and bool(re.search("[a-z]", text)))
        )
        ad = _advertised(row, headline, body, params)
        reasons = ["主题匹配" if relevant else "主题相关性不足"]
        if not lang_ok:
            reasons.append("语言与偏好不符")
        if preferred == kind:
            reasons.append("玩家体验优先社区" if kind == "community" else "事实优先疑似官方来源")
        if ad:
            reasons.insert(0, "疑似广告或商业推广")
        status = "ad" if ad else "keep" if relevant and lang_ok else "review"
        item = dict(
            title=title, url=url, excerpt=content[:300], status=status, reasons=reasons, kind=kind
        )
        score = (relevant, lang_ok, kind == preferred, _matches(terms, headline), bool(body))
        if key not in unique or (ad, score) > unique[key][:2]:
            unique[key] = (ad, score, item)

    order = {"keep": 2, "review": 1, "ad": 0}
    ranked = sorted(unique.values(), key=lambda x: (order[x[2]["status"]], x[1]), reverse=True)
    excerpts = set()
    for _, _, item in ranked:
        if item["status"] != "keep":
            continue
        fingerprint = re.sub(r"[\W_]+", "", _normalize(item["excerpt"]))
        # Short snippets (e.g. release dates) can agree without being syndication.
        if len(fingerprint) >= 48:
            if fingerprint in excerpts:
                item["status"] = "review"
                item["reasons"].insert(0, "长摘要重复，可能为转载，不计为独立观点")
            excerpts.add(fingerprint)
    return sorted((item for _, _, item in ranked), key=lambda x: -order[x["status"]])
