"""Bind explicit clock claims to a narrowly recognized named Chinese place."""

import re

_SUFFIXES = (
    "图书馆",
    "博物馆",
    "体育馆",
    "阅览室",
    "实验室",
    "工作室",
    "健身房",
    "办事处",
    "地铁站",
    "火车站",
    "美术馆",
    "展览馆",
    "展览厅",
    "文化馆",
    "纪念馆",
    "展馆",
    "书苑",
    "书店",
    "学校",
    "医院",
    "车站",
    "机场",
    "码头",
    "园区",
    "校区",
    "门店",
    "商场",
    "餐厅",
    "景区",
    "剧院",
    "影院",
    "展厅",
    "中心",
    "教室",
)
_ENTITY_CHAR = re.compile(r"[\u3400-\u9fffA-Za-z0-9·]")
_CLOCK = re.compile(
    r"(?<![A-Za-z0-9_])(?<!\d:)(?:[01][0-9]|2[0-3]):[0-5][0-9](?![A-Za-z0-9_]|:\d)"
)
_CLAUSE_BREAK = re.compile(r"[。！？!?；;\n]+")
_PLACE_CONTEXT_PREFIXES = (
    "麻烦问一下",
    "我想问一下",
    "想问一下",
    "请问一下",
    "请帮我查一下",
    "帮我查一下",
    "麻烦告诉我",
    "能否告知我",
    "请告诉我",
    "告诉我",
    "我想知道",
    "我想问",
    "请问",
    "查一下",
    "查询一下",
    "查询",
    "附近的",
    "附近",
    "位于",
    "坐落于",
    "去",
    "到",
    "在",
)


def _named_places(text):
    """Return full contiguous place forms ending in a supported suffix.

    Preserve city/district prefixes so identically named venues in different
    locations do not collapse to the same suffix. Common query lead-ins are
    stripped; otherwise an unfamiliar lead-in stays in the token and causes
    a conservative mismatch instead of silently shortening the place name.
    """
    places = set()
    for suffix in _SUFFIXES:
        for match in re.finditer(re.escape(suffix), text):
            start = match.start()
            while start > 0 and _ENTITY_CHAR.fullmatch(text[start - 1]):
                start -= 1
            prefix = text[start : match.start()]
            changed = True
            while changed:
                changed = False
                for context in _PLACE_CONTEXT_PREFIXES:
                    if prefix.startswith(context):
                        prefix = prefix[len(context) :]
                        changed = True
                        break
            if len(prefix) >= 2:
                places.add(prefix + suffix)
    return places


def _clauses(text):
    return [part.strip() for part in _CLAUSE_BREAK.split(text) if part.strip()]


def _has_clock(text, clock):
    return any(match.group() == clock for match in _CLOCK.finditer(text))


def schedule_object_supported(question, answer, citations, clock_times):
    """Require a named place and each clock value to co-occur in a cited clause.

    This conservative check only handles one recognized place per question.
    An answer naming a different recognized place, or an ambiguous multi-place
    question, fails closed. Citations have already passed exact quote/span
    validation before this function is called.
    """
    places = _named_places(question)
    if not places:
        return True
    if len(places) != 1:
        return False
    target = next(iter(places))

    answer_clauses = [
        (clause, {clock for clock in clock_times if _has_clock(clause, clock)})
        for clause in _clauses(answer)
    ]
    answer_clauses = [(clause, clocks) for clause, clocks in answer_clauses if clocks]
    for clause, clocks in answer_clauses:
        answer_places = _named_places(clause)
        if answer_places and answer_places != {target}:
            return False
        for clock in clocks:
            supported = any(
                _has_clock(cited_clause, clock)
                and _named_places(cited_clause) == {target}
                for citation in citations
                for cited_clause in _clauses(citation["quote"])
            )
            if not supported:
                return False
    return True
