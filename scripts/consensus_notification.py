"""Deterministic Consensus Radar Telegram notification helpers.

No network calls or credentials are handled here; sending is owned by the
post-validation GitHub Actions job.
"""
from __future__ import annotations

import hashlib
import html
import json
from typing import Any

WEBSITE_URL = "https://hanjhou2000716.github.io/consensus-radar/"
CREATOR_ORDER = ("yutinghao", "jenny", "gooaye")
CREATOR_LABELS = {"yutinghao": "🦉 游庭皓", "jenny": "🦋 財女珍妮", "gooaye": "🐳 股癌"}
PRICE_KEYS = {"close", "changePct", "closeDate"}


def content_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Return only editorial data; price refreshes cannot change this payload."""
    creators = [{
        key: creator.get(key) for key in ("creator", "latestDate", "latestTitle", "oneLiner", "stanceLabel")
    } for creator in data.get("creators", [])]
    episodes = [{
        key: episode.get(key) for key in ("creator", "ep", "date", "title", "summary", "sourceUrl")
    } for episode in data.get("episodes", [])]
    cards = []
    for card in data.get("cards", []):
        cards.append({
            key: card.get(key) for key in (
                "symbol", "name", "sector", "direction", "consensus7", "consensus14",
                "score100", "creatorCount", "sameDirectionCount", "mentionCount",
                "latestDate", "latestLabel", "creatorViews", "history"
            )
        })
    return {
        "creators": sorted(creators, key=lambda x: str(x.get("creator"))),
        "episodes": sorted(episodes, key=lambda x: (str(x.get("date")), str(x.get("creator")), str(x.get("ep")))),
        "cards": sorted(cards, key=lambda x: str(x.get("symbol"))),
        "sectors": data.get("sectors", []),
        "overview": {
            key: data.get("overview", {}).get(key)
            for key in ("direction", "directionLabel", "directionScore", "headline", "topTargets")
        },
    }


def content_version(data: dict[str, Any]) -> str:
    encoded = json.dumps(content_payload(data), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def episode_ids(data: dict[str, Any]) -> set[str]:
    return {f"{e.get('creator')}:{e.get('ep')}:{e.get('date')}" for e in data.get("episodes", [])}


def _sector_pair(data: dict[str, Any]) -> tuple[str, str]:
    sectors = [s for s in data.get("sectors", []) if s.get("sector") != "ETF/指數"]
    if not sectors:
        return "尚無明確族群", "尚無明確族群"
    return (
        str(max(sectors, key=lambda s: s.get("score14", 0)).get("sector", "尚無明確族群")),
        str(min(sectors, key=lambda s: s.get("score14", 0)).get("sector", "尚無明確族群")),
    )


def _stance_icon(direction: str) -> str:
    return {"bullish": "📈", "bearish": "📉", "neutral": "➖"}.get(direction, "➖")


def _date_label(data: dict[str, Any]) -> str:
    date = data.get("overview", {}).get("asOf") or data.get("meta", {}).get("updatedAt", "")[:10]
    return f"{date[5:7]}/{date[8:10]}" if len(date) >= 10 else date or "日期未標示"


def render_message(previous: dict[str, Any], current: dict[str, Any]) -> str:
    """Render concise HTML; caller decides whether the versions differ."""
    overview = current.get("overview", {})
    top = overview.get("topTargets", [])[:3]
    targets = "・".join(
        f"{html.escape(str(item.get('symbol', '—')))} {_stance_icon(str(item.get('direction', 'neutral')))}"
        for item in top
    ) or "尚無重點標的"
    creators = {c.get("creator"): c for c in current.get("creators", [])}
    lines = [f"📡 <b>Consensus Radar｜{html.escape(_date_label(current))}</b>", ""]
    score = overview.get("directionScore", 0)
    score_text = f"{int(score):+d}" if isinstance(score, (int, float)) else str(score)
    lines += [f"🧭 方向 <b>{score_text} {html.escape(str(overview.get('directionLabel', '中性')))}</b>｜🏆 {targets}", ""]
    for key in CREATOR_ORDER:
        creator = creators.get(key)
        if not creator:
            lines.append(f"{CREATOR_LABELS[key]}：本次沒有可用摘要")
            continue
        text = str(creator.get("oneLiner") or "本次沒有可用摘要")
        latest = str(creator.get("latestDate") or "")
        current_dates = [e.get("date") for e in current.get("episodes", []) if e.get("creator") == key]
        previous_dates = [e.get("date") for e in previous.get("episodes", []) if e.get("creator") == key]
        newest = max(current_dates, default=latest)
        changed = newest and newest not in previous_dates
        date_prefix = f"（{newest[5:7]}/{newest[8:10]}）" if newest and not changed else ""
        lines.append(f"{CREATOR_LABELS[key]}{date_prefix}：{html.escape(text)}")
    prev_score = previous.get("overview", {}).get("directionScore")
    delta = score - prev_score if isinstance(score, (int, float)) and isinstance(prev_score, (int, float)) else None
    delta_text = f"{int(prev_score):+d}→{int(score):+d}" if delta is not None else f"目前 {score_text}"
    new_episodes = sorted(episode_ids(current) - episode_ids(previous))
    titles = []
    lookup = {f"{e.get('creator')}:{e.get('ep')}:{e.get('date')}": e for e in current.get("episodes", [])}
    for identity in new_episodes:
        e = lookup[identity]
        label = next((c.get("name") or e.get("creator") for c in current.get("creators", []) if c.get("creator") == e.get("creator")), e.get("creator"))
        titles.append(f"{label} {e.get('date')}")
    change_note = "新增 " + "、".join(titles) if titles else "內容觀點更新"
    lines += ["", f"🔄 方向 {delta_text}；{html.escape(change_note)}"]
    disagreements = overview.get("disagreements") or []
    disagreement_text = "無明顯分歧" if not disagreements else "、".join(
        str(x.get("symbol", x.get("name", "標的"))) for x in disagreements[:3]
    )
    strongest, weakest = _sector_pair(current)
    lines += [
        f"⚖️ 分歧：{html.escape(disagreement_text)}",
        f"📊 族群：{html.escape(strongest)} 💪、{html.escape(weakest)} 📉",
    ]
    sources = []
    for identity in new_episodes:
        e = lookup[identity]
        url = e.get("sourceUrl")
        if url:
            label = next((c.get("name") for c in current.get("creators", []) if c.get("creator") == e.get("creator")), e.get("creator"))
            sources.append(f'<a href="{html.escape(str(url), quote=True)}">{html.escape(str(label))} {html.escape(str(e.get("date")))}</a>')
    if not sources:
        sources = [html.escape(str(e.get("sourceUrl"))) for e in current.get("episodes", [])[:3] if e.get("sourceUrl")]
    lines += ["", "📚 來源：" + ("、".join(sources) or "詳見網站"), f'🔗 <a href="{WEBSITE_URL}">開啟 Consensus Radar</a>']
    return "\n".join(lines)


def changed(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    return content_version(previous) != content_version(current)
