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
CREATOR_ORDER = ("yutinghao", "jenny", "gooaye", "laoyu")
CREATOR_LABELS = {"yutinghao": "🦉 游庭皓", "jenny": "🦋 財女珍妮", "gooaye": "🐳 股癌", "laoyu": "🐢 老余"}
PRICE_KEYS = {"close", "changePct", "closeDate"}


def content_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Return only editorial data; price refreshes cannot change this payload."""
    creators = [{
        key: creator.get(key) for key in ("creator", "latestDate", "latestTitle", "oneLiner", "telegramBrief", "stanceLabel")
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
    sectors = [s for s in data.get("sectors", [])
               if s.get("sector") not in {"ETF/指數", "ETF／指數"}
               and isinstance(s.get("score14"), (int, float))]
    positive = [s for s in sectors if s["score14"] > 0]
    negative = [s for s in sectors if s["score14"] < 0]
    strongest = max(positive, key=lambda s: (s["score14"], str(s["sector"])))["sector"] if positive else "尚無正向族群"
    weakest = min(negative, key=lambda s: (s["score14"], str(s["sector"])))["sector"] if negative else "尚無負向族群"
    return str(strongest), str(weakest)


def _stance_icon(direction: str) -> str:
    return {"bullish": "📈", "bearish": "📉", "neutral": "➖", "divergent": "⚖️"}.get(direction, "➖")


def _date_label(data: dict[str, Any]) -> str:
    date = data.get("overview", {}).get("asOf") or data.get("meta", {}).get("updatedAt", "")[:10]
    return f"{date[5:7]}/{date[8:10]}" if len(date) >= 10 else date or "日期未標示"


def disagreements(data: dict[str, Any]) -> list[tuple[str, str]]:
    found = []
    for card in data.get("cards", []):
        latest: dict[str, dict[str, Any]] = {}
        for view in card.get("creatorViews", []):
            creator = str(view.get("creator", ""))
            old = latest.get(creator)
            if old is None or str(view.get("date", "")) >= str(old.get("date", "")):
                latest[creator] = view
        bullish = [v for v in latest.values() if v.get("stance") == "bullish"]
        bearish = [v for v in latest.values() if v.get("stance") == "bearish"]
        if bullish and bearish:
            names = []
            for v in bullish[:1]:
                names.append(f"{CREATOR_LABELS.get(v.get('creator'), v.get('creator'))} 📈")
            for v in bearish[:1]:
                names.append(f"{CREATOR_LABELS.get(v.get('creator'), v.get('creator'))} 📉")
            found.append((str(card.get("symbol", "")), "・".join(names)))
    return found


def stance_changes(previous: dict[str, Any], current: dict[str, Any]) -> list[str]:
    labels = {"bullish": "偏多", "bearish": "偏空", "neutral": "中立", "mention": "提及"}
    def latest_views(data: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        for card in data.get("cards", []):
            symbol = str(card.get("symbol", ""))
            for view in card.get("creatorViews", []):
                key = (symbol, str(view.get("creator", "")))
                old = latest.get(key)
                if old is None or str(view.get("date", "")) >= str(old.get("date", "")):
                    latest[key] = view
        return latest
    old_views = latest_views(previous)
    changes = []
    for (symbol, creator), view in latest_views(current).items():
        old = old_views.get((symbol, creator))
        before, after = (old or {}).get("stance"), view.get("stance")
        if old and before in labels and after in labels and before != after:
            name = CREATOR_LABELS.get(creator, creator)
            changes.append((str(view.get("date", "")), f"{symbol} {name} {labels[before]}→{labels[after]}"))
    changes.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [text for _, text in changes[:2]]


def render_message(previous: dict[str, Any], current: dict[str, Any],
                   selected_episodes: set[str] | None = None, daily: bool = False) -> str:
    """Render one short, source-linked Consensus Radar digest."""
    overview = current.get("overview", {})
    creators = {c.get("creator"): c for c in current.get("creators", [])}
    eps = current.get("episodes", [])
    previous_ids = episode_ids(previous)
    current_ids = episode_ids(current)
    new_ids = current_ids - previous_ids if selected_episodes is None else selected_episodes
    new_eps = [e for e in eps if episode_ids({"episodes": [e]}) & new_ids]
    included = {e.get("creator") for e in new_eps}
    if daily:
        # Fixed weekday digest always carries all four creator briefs.
        included = {key for key in CREATOR_ORDER if key in creators}
    elif not new_eps:
        old = {c.get("creator"): c for c in previous.get("creators", [])}
        included = {key for key, c in creators.items() if c != old.get(key)}
    date = _date_label(current)
    lines = [f"📡 <b>Consensus Radar｜{html.escape(date)}</b>"]
    score = overview.get("directionScore")
    label = overview.get("directionLabel")
    score_text = f"{int(score):+d}" if isinstance(score, (int, float)) else "資料不足"
    direction = html.escape(str(label)) if label else "資料不足"
    lines.append(f"🧭 方向 <b>{score_text} {direction}</b>")
    top = overview.get("topTargets", [])[:3]
    targets = "・".join(
        f"{html.escape(str(item.get('symbol', '—')))} {_stance_icon(str(item.get('direction', 'neutral')))}"
        for item in top
    )
    lines[-1] += f"｜🏆 {targets or '尚無重點標的'}"
    lines.append("")
    for key in CREATOR_ORDER:
        creator = creators.get(key)
        if not creator or key not in included:
            continue
        brief = str(creator.get("telegramBrief") or creator.get("oneLiner") or "").strip()
        brief = " ".join(brief.split())
        if not brief:
            brief = "目前沒有可核對的最新摘要。"
        latest = str(creator.get("latestDate") or "")
        has_new = any(e.get("creator") == key and episode_ids({"episodes": [e]}).issubset(new_ids)
                      for e in eps)
        prefix = ""
        if latest and not has_new:
            prefix = f"（{latest[5:7]}/{latest[8:10]}）"
        lines.append(f"{CREATOR_LABELS[key]}{prefix}：{html.escape(brief)}")
    delta = None
    old_score = previous.get("overview", {}).get("directionScore")
    if isinstance(score, (int, float)) and isinstance(old_score, (int, float)):
        delta = f"{int(old_score):+d}→{int(score):+d}"
    changes = []
    if delta:
        changes.append(f"方向 {delta}")
    if new_eps:
        labels = []
        for e in new_eps[:2]:
            name = next((c.get("name") for c in current.get("creators", [])
                         if c.get("creator") == e.get("creator")), e.get("creator", "新節目"))
            labels.append(f"{name} {e.get('label') or e.get('date')}")
        changes.append("新增 " + "、".join(labels))
    stance_updates = stance_changes(previous, current)
    if stance_updates:
        changes.append("觀點 " + "、".join(stance_updates))
    if changes:
        lines += ["", "🔄 " + "；".join(changes)]
    conflicts = disagreements(current)
    conflict_text = "、".join(f"{symbol}｜{desc}" for symbol, desc in conflicts[:2]) if conflicts else "無明顯分歧"
    lines.append(f"⚖️ 分歧：{html.escape(conflict_text)}")
    strongest, weakest = _sector_pair(current)
    lines.append(f"📊 族群：{html.escape(strongest)} 💪・{html.escape(weakest)} 📉")
    source_eps = new_eps or [e for e in eps if e.get("creator") in included][:3]
    sources = []
    for e in source_eps:
        url = str(e.get("sourceUrl") or "")
        if url.startswith("https://"):
            label = next((c.get("name") for c in current.get("creators", [])
                          if c.get("creator") == e.get("creator")), e.get("creator"))
            sources.append(f'<a href="{html.escape(url, quote=True)}">{html.escape(str(label))}</a>')
    lines += ["", "📚 " + ("・".join(sources) if sources else "來源詳見網站")]
    return "\n".join(lines)


def render_keyboard() -> dict[str, Any]:
    return {"inline_keyboard": [[{
        "text": "🎙️ Consensus Radar",
        "web_app": {"url": WEBSITE_URL},
    }]]}


def changed(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    return content_version(previous) != content_version(current)
