"""Pure synthetic trial helpers. No provider client, DNS or credential loading."""

import html
import shutil
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Request
from starlette.responses import JSONResponse
from vka_api.import_routes import _parse_json
from vka_api.local_http import problem
from vka_core.config import Settings
from vka_core.fetch_supervisor import FetchProcessError
from vka_core.import_jobs import ImportJobError

CATALOG = {
    "hours": ("开放时间", "青岚资料室每周六上午九点开放，下午五点关闭。周日闭馆。"),
    "fees": ("查阅与复印费用", "青岚资料室查阅资料免费。复印每页人民币一元。"),
    "rules": ("借阅规则", "青岚资料室借阅资料需要登记，最多借阅两本，七天内归还。"),
}
PAGES = {f"https://example.org/{slug}": excerpt for slug, (_, excerpt) in CATALOG.items()}
SEED = (
    "青岚资料室位于合成城市的书林路十八号。本资料仅用于模拟试用。\n"
    "【关系：青岚资料室｜位于｜书林路】\n【关系：书林路｜位于｜合成城市】"
)
# Opt-in synthetic demo: users must upload both TXT examples themselves. Match
# only these exact sentences in supplied chunks, never filenames or source labels.
OVERVIEW_QUESTION = (
    "请概览当前主题已索引的资料，列出1–3条有来源支持的要点，每条附引用；"
    "再简要列出资料尚未说明的问题。只依据当前资料，不要推断。"
)
CONFLICT_QUESTION = "2026年11月6日，青岚资料室查阅资料需要提前几天预约？"
CONFLICT_QUOTES = (
    "2026年11月6日，青岚资料室查阅资料须提前三天预约。",
    "2026年11月6日，青岚资料室查阅资料须提前七天预约。",
)
CONFLICT_SOURCE_TEXTS = frozenset(
    {
        "合成冲突示例甲（仅用于显式模拟试用，不是真实预约规则）\n"
        "2026年11月6日，青岚资料室查阅资料须提前三天预约。\n",
        "合成冲突示例乙（仅用于显式模拟试用，不是真实预约规则）\n"
        "2026年11月6日，青岚资料室查阅资料须提前七天预约。\n",
    }
)
PARTIAL_QUESTION = "青岚资料室在哪里？它周日几点开放？"
PARTIAL_QUOTE = "青岚资料室位于合成城市的书林路十八号。"
FIXTURE_QUESTIONS = {
    "location": ("资料室在哪里？", "青岚资料室在哪里？"),
    "hours": ("青岚资料室周六几点开放？", "青岚资料室周日几点开放？"),
    "fees": (
        "青岚资料室查阅资料收费吗？复印多少钱？",
        "青岚资料室查阅资料收费吗？",
    ),
    "rules": ("青岚资料室借阅规则是什么？",),
}
FIXTURE_EXCERPTS = {
    "location": PARTIAL_QUOTE,
    **{slug: excerpt for slug, (_title, excerpt) in CATALOG.items()},
}
FIXTURE_SOURCE_TEXTS = frozenset({SEED, *FIXTURE_EXCERPTS.values()})
FIXTURE_EVIDENCE_MARKERS = {
    "location": ("青岚资料室", "资料室"),
    "hours": ("开放", "营业", "闭馆", "周六", "周日", "上午", "下午"),
    "fees": ("费用", "收费", "免费", "复印", "人民币", "元"),
    "rules": ("借阅", "借书", "归还", "登记", "本", "天"),
}


async def discovery_preview(request: Request):
    """Preview only the built-in pages, using the terms in the explicit query."""
    if request.scope.get("query_string"):
        return problem(400, "invalid_query")
    raw = await request.body()
    if len(raw) > 2048:
        return problem(413, "body_too_large")
    try:
        body = _parse_json(raw)
    except (ValueError, RecursionError):
        return problem(400, "invalid_json")
    if not isinstance(body, dict) or set(body) != {"query"}:
        return problem(422, "invalid_query")
    value = body["query"]
    if not isinstance(value, str) or any(unicodedata.category(c) in {"Cc", "Cs"} for c in value):
        return problem(422, "invalid_query")
    query = value.strip()
    if not 1 <= len(query) <= 120:
        return problem(422, "invalid_query")
    terms = query.casefold().split()
    candidates = [
        {
            "title": title,
            "source_id": f"trial-{slug}",
            "url": f"https://example.org/{slug}",
            "excerpt": excerpt,
        }
        for slug, (title, excerpt) in CATALOG.items()
        if all(term in (title + " " + excerpt).casefold() for term in terms)
    ]
    return JSONResponse(
        {"query": query, "provider": "trial_catalog_v1", "candidates": candidates},
        headers={"Cache-Control": "no-store"},
    )


def register_discovery(app):
    app.add_api_route("/v1/trial/discovery-preview", discovery_preview, methods=["POST"])


class TrialSettings(Settings):
    """Ignore process environment, dotenv and file secrets in this explicit trial."""

    @classmethod
    def settings_customise_sources(
        cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings
    ):
        return (init_settings,)


def index_one(workspace, stop):
    """Drop a fenced-out claim; never resubmit it or stop unrelated trial work."""
    claim = workspace.claim_import("trial-index")
    if not claim:
        return
    try:
        payload = workspace.payload(claim["id"], claim["lease_token"])
        vectors = [
            [1.0] + [0.0] * 1023 for document in payload["documents"] for _ in document["chunks"]
        ]
        workspace.publish(claim["id"], claim["lease_token"], vectors, stop=stop)
    except ImportJobError as exc:
        if exc.code != "lease_lost":
            raise


def _contains_only_fixture_text(evidence, allowed_texts):
    """Accept special demos only when every current evidence row is a fixture."""
    normalized_allowed = {text.strip() for text in allowed_texts}
    if not isinstance(evidence, list):
        return False
    for row in evidence:
        if not isinstance(row, dict):
            return False
        text = row.get("text")
        if not isinstance(text, str) or text.strip() not in normalized_allowed:
            return False
    return True


def answer(bundle):
    """Answer only fixed demonstrations whose topic and exact quote are present."""
    if bundle.get("question") == OVERVIEW_QUESTION:
        bullets = []
        citations = []
        seen = set()
        for evidence in bundle.get("evidence", []):
            text = evidence.get("text")
            chunk_id = evidence.get("chunk_id")
            if (
                not isinstance(text, str)
                or len(text.strip()) < 2
                or not isinstance(chunk_id, str)
                or not chunk_id.strip()
                or chunk_id in seen
            ):
                continue
            quote = text.strip()[:240]
            seen.add(chunk_id)
            bullets.append(f"- {quote}【引用：{chunk_id}】")
            citations.append({"chunk_id": chunk_id, "quote": quote})
            if len(bullets) == 3:
                break
        if not citations:
            return {
                "status": "insufficient_evidence",
                "answer": "当前已索引资料没有可引用的内容，无法生成主题概览。",
                "citations": [],
            }
        bullets.append("- 尚未回答：这些摘录没有明确覆盖的具体问题仍需单独核对；本模拟不会推断。")
        return {
            "status": "answered",
            "answer": "【模拟概览：仅验证流程，未作语义判断】\n" + "\n".join(bullets),
            "citations": citations,
        }
    if bundle.get("question") == PARTIAL_QUESTION:
        evidence = bundle.get("evidence", [])
        if not _contains_only_fixture_text(evidence, {SEED, PARTIAL_QUOTE}):
            return {
                "status": "insufficient_evidence",
                "answer": "现有资料不足以回答该问题。",
                "citations": [],
            }
        match = next(
            (
                row
                for row in evidence
                if isinstance(row, dict)
                if isinstance(row.get("text"), str)
                and PARTIAL_QUOTE in row["text"]
                and isinstance(row.get("chunk_id"), str)
                and row["chunk_id"].strip()
            ),
            None,
        )
        if match is None:
            return {
                "status": "insufficient_evidence",
                "answer": "现有资料不足以回答该问题。",
                "citations": [],
            }
        return {
            "status": "partially_answered",
            "answer": PARTIAL_QUOTE,
            "citations": [{"chunk_id": match["chunk_id"], "quote": PARTIAL_QUOTE}],
            "unanswered_questions": ["它周日几点开放？"],
        }
    if bundle.get("question") == CONFLICT_QUESTION:
        evidence = bundle.get("evidence", [])
        if not _contains_only_fixture_text(evidence, CONFLICT_SOURCE_TEXTS):
            return {
                "status": "insufficient_evidence",
                "answer": "现有资料不足以确认分歧范围。",
                "citations": [],
            }
        matches = [
            [
                row
                for row in evidence
                if isinstance(row, dict)
                if isinstance(row.get("text"), str)
                and quote in row["text"]
                and isinstance(row.get("source_id"), str)
                and row["source_id"].strip()
                and isinstance(row.get("chunk_id"), str)
                and row["chunk_id"].strip()
            ]
            for quote in CONFLICT_QUOTES
        ]
        for first in matches[0]:
            for second in matches[1]:
                if (
                    first["source_id"] != second["source_id"]
                    and first["chunk_id"] != second["chunk_id"]
                ):
                    return {
                        "status": "conflicting_evidence",
                        "answer": (
                            "【模拟分歧：仅验证流程，未作语义判断】两份合成示例的预约天数不同。"
                        ),
                        "citations": [
                            {"chunk_id": row["chunk_id"], "quote": quote}
                            for row, quote in zip((first, second), CONFLICT_QUOTES)
                        ],
                    }

    question = bundle.get("question")
    if isinstance(question, str):
        categories = [
            category
            for category, questions in FIXTURE_QUESTIONS.items()
            if question.strip() in questions
        ]
        if len(categories) == 1:
            evidence_rows = bundle.get("evidence", [])
            if not _contains_only_fixture_text(evidence_rows, FIXTURE_SOURCE_TEXTS):
                return {
                    "status": "insufficient_evidence",
                    "answer": (
                        "模拟模式不会判断检索资料是否回答了当前问题，因此本次不生成答案。"
                        "请核对资料原文或补充相关资料后再问。"
                    ),
                    "citations": [],
                }
            slug = categories[0]
            expected = FIXTURE_EXCERPTS[slug]
            allowed_texts = {expected}
            if slug == "location":
                allowed_texts.add(SEED)
            matching = []
            conflicting_evidence = False
            for evidence in evidence_rows:
                text = evidence.get("text")
                chunk_id = evidence.get("chunk_id")
                if not isinstance(text, str):
                    continue
                if any(marker in text for marker in FIXTURE_EVIDENCE_MARKERS[slug]):
                    normalized = text.strip()
                    if normalized not in FIXTURE_SOURCE_TEXTS:
                        conflicting_evidence = True
                        break
                    if (
                        normalized in allowed_texts
                        and isinstance(chunk_id, str)
                        and chunk_id.strip()
                    ):
                        matching.append(chunk_id)
            if matching and not conflicting_evidence:
                return {
                    "status": "answered",
                    "answer": "【模拟摘录：仅验证流程，未作语义判断】。\n" + expected,
                    "citations": [{"chunk_id": matching[0], "quote": expected}],
                }
    return {
        "status": "insufficient_evidence",
        "answer": (
            "模拟模式不会判断检索资料是否回答了当前问题，因此本次不生成答案。"
            "请核对资料原文或补充相关资料后再问。"
        ),
        "citations": [],
    }


def fetch(url, *, allowed_hosts, on_attempt, heartbeat, stop, wall_seconds):
    # Reject before admission and never fall back to any network transport.
    if url not in PAGES or allowed_hosts != ["example.org"]:
        raise FetchProcessError("fetch_failed")
    if stop.is_set():
        raise FetchProcessError("stopped")
    if wall_seconds <= 0 or not heartbeat():
        raise FetchProcessError("lease_lost")
    if not on_attempt(url):
        raise FetchProcessError("lease_lost")
    return {
        "raw": PAGES[url].encode(),
        "media_type": "text/plain",
        "original_uri": url,
        "resolved_uri": url,
        "fetched_at": datetime.now(UTC).isoformat(),
    }


def prepare_web(source: Path, destination: Path, *, persistent=False):
    """Copy a trusted local build; the original application is never edited."""
    if destination.exists() or destination.is_symlink():
        raise ValueError("new trial web directory required")
    entries = list(source.rglob("*"))
    if source.is_symlink() or any(p.is_symlink() for p in entries):
        raise ValueError("trial build must not contain links")
    files = [p for p in entries if p.is_file()]
    if len(files) > 512 or sum(p.stat().st_size for p in files) > 64 * 1024**2:
        raise ValueError("trial build too large")
    original = (source / "index.html").read_text(encoding="utf-8")
    if original.count("<body>") != 1 or original.count("</head>") != 1:
        raise ValueError("unsupported trial build")
    urls = "、".join("<code>" + html.escape(url) + "</code>" for url in PAGES)
    notice = (
        "<strong>模拟模式 · 本机保留</strong>　回答、向量和费用数字均为模拟；不调用真实模型或外站。"
        "请只使用合成资料。输入 stop 正常退出后数据保留；删除主题不等于删除整个工作区。"
        if persistent
        else (
            "<strong>模拟模式 · 临时数据</strong>　回答、向量和费用数字均为模拟；"
            "不调用真实模型或外站。"
            "退出演示后本次资料与会话会删除。请使用合成资料。"
        )
    )
    banner = (
        '<aside class="vka-trial-banner" data-vka-discovery="trial_catalog_v1" '
        'aria-label="模拟试用提示">' + notice + "<details><summary>试用步骤与可用示例网址</summary>"
        "<p>先选择“青岚资料室 · 模拟试用”，在“模型与授权”明确设置模拟额度与数据类别，"
        "再进入会话提问并查看引用。也可新建空主题，授权后试自动补采。</p>"
        "<p>来源host仅填 <code>example.org</code>；支持的指定网址：" + urls + "。"
        "采集及索引会自动推进；其他网址会拒绝。模型名称仅为协议兼容字段，当前不会真实外发。</p>"
        "</details></aside>"
    )
    shutil.copytree(source, destination)
    assets = destination / "assets"
    assets.mkdir(exist_ok=True)
    css = assets / "vka-trial-mode.css"
    with css.open("x", encoding="utf-8") as file:
        file.write(
            ".vka-trial-banner{padding:14px 20px;background:#fff2cd;color:#392e10;"
            "border-bottom:2px solid #b48216;font:15px/1.6 system-ui;overflow-wrap:anywhere}"
            ".vka-trial-banner summary{cursor:pointer;font-weight:600}"
        )
    (destination / "index.html").write_text(
        original.replace(
            "</head>", '<link rel="stylesheet" href="/app/assets/vka-trial-mode.css"></head>'
        ).replace("<body>", "<body>" + banner),
        encoding="utf-8",
    )
    return destination
