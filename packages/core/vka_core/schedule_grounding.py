"""Bind explicit clock claims to a narrowly recognized named Chinese place."""

import re
from datetime import date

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
_ISO_DATE = re.compile(
    r"(?<!\d)(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})(?=\d{1,2}:|\D|$)"
)
_CHINESE_DATE = re.compile(
    r"(?<!\d)(?P<year>\d{4})年(?P<month>\d{1,2})月(?P<day>\d{1,2})日(?=\d{1,2}:|\D|$)"
)
_INVALID_CALENDAR_DATE = object()
_CLAUSE_BREAK = re.compile(r"[。！？!?；;\n]+")
_WEEKDAY_RANGE = re.compile(
    r"(?:星期|礼拜|周)(?P<start>[一二三四五六日天])(?!次)\s*(?:至|到|[-—~～])\s*"
    r"(?:(?:星期|礼拜|周))?(?P<end>[一二三四五六日天])(?!次)"
)
_WEEKDAY = re.compile(r"(?:星期|礼拜|周)(?P<day>[一二三四五六日天])(?!次)")
_WEEKDAY_QUESTION_FOCUS = re.compile(
    r"(?:几点|几时|何时|什么时候|什么时间|什么时刻|"
    r"营业时间|开放时间|闭馆时间|开门时间|关门时间|营业|开放|闭馆|开门|关门)"
)
_WEEKDAY_QUESTION_GAP = re.compile(
    r"[\s]*(?:(?:的|营业|开放|闭馆|开馆|关门|开门|时间|时刻|时段|"
    r"为|是|到|几点|上午|下午|早上|晚上|凌晨|中午|傍晚|清晨|午后|晚间))*[\s]*"
)
_DAILY_SCHEDULE = re.compile(r"(?:每日|每天|天天)")
_DAY_INDEX = {day: index for index, day in enumerate("一二三四五六日")}
_SCHEDULE_COMMA = re.compile(r"[，,]")
_SCHEDULE_LIMITER = re.compile(r"(?:工作日|工作天|平日|周末|节假日|休息日|除外|不含|不包括|除)")
_ANSWER_SCOPE_LIMITER = re.compile(
    r"(?:工作日|工作天|平日|周末|节假日|假期|寒假|暑假|学期|旺季|淡季|"
    r"除外|不含|不包括|除|仅限|仅|只有|限于)"
)
_WEEKDAY_ALTERNATIVE = re.compile(r"(?:或|或者|还是|/|／)")
_WEEKDAY_EXCLUSION_PREFIX = re.compile(r"(?:除了?|不含|不包括|排除)\s*$")
_WEEKDAY_EXCLUSION_SUFFIX = re.compile(r"^\s*(?:除外|外|休息|不营业|不开放|停业|例外)")
_CLOCK_PREFIX_GAP = re.compile(
    r"[\s]*(?:(?:的|营业|开放|闭馆|开始|结束|发车|发船|"
    r"时间|时刻|为|是|至|到|上午|下午|早上|晚上|凌晨|中午|傍晚|清晨|午后|晚间))*[\s]*"
)
_CLOCK_RANGE_PREFIX = re.compile(
    r"(?:(?:营业|开放|闭馆|开馆|关门|开门|时间|时刻|为|是|上午|下午|"
    r"早上|晚上|凌晨|中午|傍晚|清晨|午后|晚间))*\s*"
    r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\s*[-—–~～至到]\s*"
)
_DAILY_CLOCK_GAP = re.compile(
    r"[\s]*(?:(?:的|在|开放|营业|闭馆|开馆|关门|开门|时间|时刻|为|是|至|到|从|"
    r"上午|下午|早上|晚上|凌晨|中午|傍晚|清晨|午后|晚间))*[\s]*"
)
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
    text = _ISO_DATE.sub(" ", text)
    text = _CHINESE_DATE.sub(" ", text)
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


def _explicit_calendar_date(text):
    """Return one valid explicit date, None, or an invalid/ambiguous sentinel."""
    matches = sorted(
        [*_ISO_DATE.finditer(text), *_CHINESE_DATE.finditer(text)],
        key=lambda match: match.start(),
    )
    if not matches:
        return None

    dates = set()
    for match in matches:
        try:
            dates.add(
                date(
                    int(match.group("year")),
                    int(match.group("month")),
                    int(match.group("day")),
                )
            )
        except ValueError:
            return _INVALID_CALENDAR_DATE
    if len(dates) != 1:
        return _INVALID_CALENDAR_DATE
    return next(iter(dates))


def _answer_clock_matches_calendar_date(text, clock, requested_date):
    """Reject an answer clock paired with an explicit conflicting/ambiguous date."""
    for clock_match in _CLOCK.finditer(text):
        if clock_match.group() != clock:
            continue
        segment, _ = _schedule_segment(text, clock_match.start())
        stated_date = _explicit_calendar_date(segment)
        if stated_date is _INVALID_CALENDAR_DATE:
            return False
        if stated_date is not None and stated_date != requested_date:
            return False
    return True


def _cited_clock_matches_calendar_date(text, clock, requested_date):
    """Require the cited clock and requested date in the same schedule segment."""
    for clock_match in _CLOCK.finditer(text):
        if clock_match.group() != clock:
            continue
        segment, _ = _schedule_segment(text, clock_match.start())
        stated_date = _explicit_calendar_date(segment)
        if stated_date != requested_date:
            continue
        segment_clock = next(
            (match for match in _CLOCK.finditer(segment) if match.group() == clock), None
        )
        if segment_clock is None:
            continue
        attached_days = _days_attached_to_clock(segment, segment_clock)
        if attached_days and stated_date.weekday() not in attached_days:
            continue
        return True
    return False


def _weekday_spans(text):
    """Return explicit weekday spans and the days each span names."""
    spans = []
    for match in _WEEKDAY_RANGE.finditer(text):
        start = _weekday_index(match.group("start"))
        end = _weekday_index(match.group("end"))
        days = {start}
        while start != end:
            start = (start + 1) % 7
            days.add(start)
        spans.append((match.start(), match.end(), days))

    for match in _WEEKDAY.finditer(text):
        if any(start <= match.start() < end for start, end, _ in spans):
            continue
        spans.append((match.start(), match.end(), {_weekday_index(match.group("day"))}))
    return sorted(spans)


def _requested_weekdays(text):
    """Find the weekday attached to the question's clock-time request.

    Earlier weekday mentions can be conversational context. When the question
    explicitly asks for a clock time, use the nearest preceding weekday and
    include only weekday spans directly joined to it as a multi-day request.
    """
    all_spans = _weekday_spans(text)
    if not all_spans:
        return None

    focuses = list(_WEEKDAY_QUESTION_FOCUS.finditer(text))
    if not focuses:
        return set()

    focus = focuses[-1]
    clause_start = max(
        (match.end() for match in _CLAUSE_BREAK.finditer(text, 0, focus.start())),
        default=0,
    )
    clause_end = next(
        (match.start() for match in _CLAUSE_BREAK.finditer(text, focus.end())),
        len(text),
    )
    spans = [
        span for span in all_spans if span[0] >= clause_start and span[1] <= clause_end
    ]
    if not spans:
        return set()

    preceding = [
        (index, span)
        for index, span in enumerate(spans)
        if span[1] <= focus.start()
    ]
    if not preceding:
        return set()

    current_index, current = preceding[-1]
    gap = text[current[1] : focus.start()]
    if not _WEEKDAY_QUESTION_GAP.fullmatch(gap):
        place_names = _named_places(gap)
        if len(place_names) != 1:
            return set()
        place = next(iter(place_names))
        remaining_gap = gap.replace(place, "", 1)
        if not _WEEKDAY_QUESTION_GAP.fullmatch(remaining_gap):
            return set()

    days = set(current[2])
    while current_index > 0:
        previous = spans[current_index - 1]
        connector = text[previous[1] : current[0]]
        if not re.fullmatch(r"[\s、和及与或/／]+", connector):
            break
        days.update(previous[2])
        current_index -= 1
        current = previous
    return days


def _weekday_index(day):
    return _DAY_INDEX["日" if day == "天" else day]


def _has_weekday_alternative(text):
    spans = _weekday_spans(text)
    return any(
        _WEEKDAY_ALTERNATIVE.search(text[left[1] : right[0]])
        for left, right in zip(spans, spans[1:])
    )


def _weekday_is_excluded(text, weekday, target=None):
    for start, end, days in _weekday_spans(text):
        if weekday not in days:
            continue
        before = text[max(0, start - 8) : start]
        after = text[end : end + 10]
        if _WEEKDAY_EXCLUSION_PREFIX.search(before) or _WEEKDAY_EXCLUSION_SUFFIX.search(after):
            segment, _ = _schedule_segment(text, start)
            places = _named_places(segment)
            if target is not None and places and places != {target}:
                continue
            return True
    return False


def _has_relevant_weekday_exclusion(text, target):
    return any(
        _weekday_is_excluded(text, day, target)
        for _, _, days in _weekday_spans(text)
        for day in days
    )


def _schedule_segment(text, position):
    """Return the comma-bounded phrase containing a schedule clock."""
    starts = [match.end() for match in _SCHEDULE_COMMA.finditer(text, 0, position)]
    ends = [match.start() for match in _SCHEDULE_COMMA.finditer(text, position)]
    start = max(starts, default=0)
    end = min(ends, default=len(text))
    return text[start:end], start


def _days_before_clock(text, clock_start):
    spans = [span for span in _weekday_spans(text) if span[1] <= clock_start]
    if not spans:
        return set()

    days = set(spans[-1][2])
    current_start = spans[-1][0]
    for previous in reversed(spans[:-1]):
        connector = text[previous[1] : current_start]
        if not re.fullmatch(r"[\s、和及与]+", connector):
            break
        days.update(previous[2])
        current_start = previous[0]

    gap = text[spans[-1][1] : clock_start]
    if not _CLOCK_PREFIX_GAP.fullmatch(gap) and not _CLOCK_RANGE_PREFIX.fullmatch(gap):
        return set()
    return days


def _days_after_clock(text, clock_end):
    spans = [span for span in _weekday_spans(text) if span[0] >= clock_end]
    if not spans:
        return set()

    next_clock = next(
        (match.start() for match in _CLOCK.finditer(text) if match.start() >= clock_end),
        len(text),
    )
    first = spans[0]
    if first[0] >= next_clock or not re.fullmatch(r"[\s（(【\[]*", text[clock_end : first[0]]):
        return set()

    days = set(first[2])
    current_end = first[1]
    for following in spans[1:]:
        if following[0] >= next_clock:
            break
        connector = text[current_end : following[0]]
        if not re.fullmatch(r"[\s、和及与]+", connector):
            break
        days.update(following[2])
        current_end = following[1]
    return days


def _days_attached_to_clock(text, clock_match):
    before = _days_before_clock(text, clock_match.start())
    after = _days_after_clock(text, clock_match.end())
    if before and after and before != after:
        return set()
    return before or after


def _cited_clock_has_place(text, clock, target):
    """Allow a multi-place sentence only when this clock's segment names target."""
    clause_places = _named_places(text)
    for clock_match in _CLOCK.finditer(text):
        if clock_match.group() != clock:
            continue
        segment, _ = _schedule_segment(text, clock_match.start())
        segment_places = _named_places(segment)
        if segment_places == {target} or (not segment_places and clause_places == {target}):
            return True
    return False


def _clock_supported_without_weekday(text, clock, quote_context, target):
    """Allow generic evidence when weekday mentions in the question are context."""
    for clock_match in _CLOCK.finditer(text):
        if clock_match.group() != clock:
            continue
        segment, _ = _schedule_segment(text, clock_match.start())
        if _weekday_spans(segment) or _ANSWER_SCOPE_LIMITER.search(segment):
            continue
        if _has_relevant_weekday_exclusion(quote_context, target):
            continue
        return True
    return False


def _clock_supported_on_weekday(text, clock, weekday, quote_context, target=None):
    """Bind a cited clock to a nearby day, range, or unqualified daily schedule."""
    for clock_match in _CLOCK.finditer(text):
        if clock_match.group() != clock:
            continue
        segment, offset = _schedule_segment(text, clock_match.start())
        segment_clock_start = clock_match.start() - offset
        segment_match = next(
            (
                match
                for match in _CLOCK.finditer(segment)
                if match.start() == segment_clock_start and match.group() == clock
            ),
            None,
        )
        if segment_match is None:
            continue
        segment_spans = _weekday_spans(segment)
        segment_days = _days_attached_to_clock(segment, segment_match)
        if segment_spans and not _SCHEDULE_LIMITER.search(segment):
            if (
                not _has_weekday_alternative(segment)
                and not _weekday_is_excluded(quote_context, weekday, target)
                and weekday in segment_days
            ):
                return True
        if not segment_spans and not _weekday_is_excluded(quote_context, weekday, target):
            daily = next(_DAILY_SCHEDULE.finditer(segment), None)
            if (
                daily
                and daily.start() < segment_clock_start
                and _DAILY_CLOCK_GAP.fullmatch(segment[daily.end() : segment_clock_start])
            ):
                return True
    return False


def _answer_clock_matches_weekday(text, clock, weekday):
    """Reject an answer that explicitly assigns its clock to another day."""
    for clock_match in _CLOCK.finditer(text):
        if clock_match.group() != clock:
            continue
        segment, offset = _schedule_segment(text, clock_match.start())
        segment_clock_start = clock_match.start() - offset
        segment_spans = _weekday_spans(segment)
        if segment_spans:
            if (
                _SCHEDULE_LIMITER.search(segment)
                or _ANSWER_SCOPE_LIMITER.search(segment)
                or _DAILY_SCHEDULE.search(segment)
                or _has_weekday_alternative(segment)
            ):
                return False
            segment_match = next(
                (
                    match
                    for match in _CLOCK.finditer(segment)
                    if match.start() == segment_clock_start and match.group() == clock
                ),
                None,
            )
            if (
                segment_match is None
                or _days_attached_to_clock(segment, segment_match) != {weekday}
            ):
                return False
        elif _ANSWER_SCOPE_LIMITER.search(segment) or _DAILY_SCHEDULE.search(segment):
            return False
    return True


def schedule_object_supported(question, answer, citations, clock_times):
    """Require a named place and each clock value to co-occur in a cited clause.

    This conservative check only handles one recognized place per question.
    An answer naming a different recognized place, or an ambiguous multi-place
    question, fails closed. Citations have already passed exact quote/span
    validation before this function is called.
    """
    requested_calendar_date = _explicit_calendar_date(question)
    if requested_calendar_date is _INVALID_CALENDAR_DATE:
        return False
    weekday_question = _ISO_DATE.sub(" ", question)
    weekday_question = _CHINESE_DATE.sub(" ", weekday_question)
    requested_weekdays = _requested_weekdays(weekday_question)
    if (
        requested_calendar_date is not None
        and requested_weekdays
        and requested_calendar_date.weekday() not in requested_weekdays
    ):
        return False
    background_weekday_context = False
    if requested_weekdays is None:
        requested_weekday = None
    elif not requested_weekdays:
        requested_weekday = None
        background_weekday_context = True
    elif len(requested_weekdays) != 1:
        return False
    else:
        requested_weekday = next(iter(requested_weekdays))

    places = _named_places(question)
    if len(places) > 1:
        return False
    target = next(iter(places), None)

    answer_clauses = [
        (clause, {clock for clock in clock_times if _has_clock(clause, clock)})
        for clause in _clauses(answer)
    ]
    answer_clauses = [(clause, clocks) for clause, clocks in answer_clauses if clocks]
    for clause, clocks in answer_clauses:
        answer_places = _named_places(clause)
        if target is not None and answer_places and answer_places != {target}:
            return False
        for clock in clocks:
            if requested_calendar_date is not None and not _answer_clock_matches_calendar_date(
                clause, clock, requested_calendar_date
            ):
                return False
            if requested_weekday is not None and not _answer_clock_matches_weekday(
                clause, clock, requested_weekday
            ):
                return False
            supported = any(
                _has_clock(cited_clause, clock)
                and (target is None or _cited_clock_has_place(cited_clause, clock, target))
                and (
                    (requested_weekday is None and not background_weekday_context)
                    or (
                        background_weekday_context
                        and _clock_supported_without_weekday(
                            cited_clause, clock, cited_clause, target
                        )
                    )
                    or (
                        requested_weekday is not None
                        and _clock_supported_on_weekday(
                        cited_clause, clock, requested_weekday, cited_clause, target
                        )
                    )
                )
                and (
                    requested_calendar_date is None
                    or _cited_clock_matches_calendar_date(
                        cited_clause, clock, requested_calendar_date
                    )
                )
                for citation in citations
                for cited_clause in _clauses(citation["quote"])
            )
            if not supported:
                return False
    return True
