"""Gate and deliver Consensus Radar Telegram posts with a durable git-branch ledger.

The delivery ledger contains only hashes and Telegram message IDs; it never
stores bot tokens or raw destination IDs. Ambiguous transport results are
recorded UNKNOWN and are not automatically retried.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .consensus_notification import changed, content_version, episode_ids, render_message
except ImportError:  # pragma: no cover - direct script entry point
    from consensus_notification import changed, content_version, episode_ids, render_message

SITE = "https://hanjhou2000716.github.io/consensus-radar/"
LEDGER_SCHEMA = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _destination() -> tuple[str, str]:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("CONSENSUS_RADAR_TELEGRAM_CHAT_ID", "").strip()
    return token, chat_id


def _verify_pages(expected: str, url: str = SITE + "data.json", timeout: int = 15) -> bool:
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "Consensus-Radar-Delivery/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    return content_version(data) == expected


def prepare(previous_path: Path, current_path: Path, ledger_path: Path, notice_path: Path, commit: str, site_url: str = SITE, wait_seconds: int = 0) -> str:
    previous, current = _load(previous_path), _load(current_path)
    previous_version, version = content_version(previous), content_version(current)
    notice = render_message(previous, current)
    notice_path.write_text(notice + "\n", encoding="utf-8")
    if not changed(previous, current):
        print("skip: no editorial content change")
        return "SKIP"
    for attempt in range(max(1, wait_seconds // 5 + 1)):
        try:
            if _verify_pages(version, site_url.rstrip("/") + "/data.json"):
                break
        except Exception:
            pass
        if attempt >= wait_seconds // 5:
            print(f"blocked: GitHub Pages does not yet serve content_version={version}")
            return "BLOCKED"
        time.sleep(5)
    token, chat_id = _destination()
    if not token or not chat_id:
        print(notice)
        print("blocked: missing TELEGRAM_BOT_TOKEN or CONSENSUS_RADAR_TELEGRAM_CHAT_ID")
        return "BLOCKED"
    ledger = _load(ledger_path) if ledger_path.exists() else {"schema": LEDGER_SCHEMA, "deliveries": {}}
    if ledger.get("schema") != LEDGER_SCHEMA or not isinstance(ledger.get("deliveries"), dict):
        raise ValueError("unsupported delivery ledger")
    key = hashlib.sha256(chat_id.encode("utf-8")).hexdigest()[:16] + ":" + version
    previous_entry = ledger["deliveries"].get(key)
    if previous_entry and previous_entry.get("status") in {"SENT", "SENDING", "UNKNOWN"}:
        print(f"skip: existing ledger status={previous_entry['status']}")
        return "SKIP"
    # An empty ledger does not prove that a new post is safe to publish.
    previous_post = ledger["deliveries"].get(key.split(":")[0] + ":" + previous_version) or {}
    message_id = previous_post.get("message_id")
    if previous_post.get("status") != "SENT" or type(message_id) is not int or message_id <= 0:
        print("skip: missing confirmed previous Telegram message_id for this destination; draft only")
        return "SKIP"
    ledger["deliveries"][key] = {
        "status": "SENDING",
        "content_version": version,
        "previous_content_version": previous_version,
        "content_commit_sha": commit,
        "episode_ids": sorted(episode_ids(current) - episode_ids(previous)),
        "destination_hash": hashlib.sha256(chat_id.encode("utf-8")).hexdigest()[:16],
        "message_sha256": hashlib.sha256(notice.encode("utf-8")).hexdigest(),
        "attempts": int((previous_entry or {}).get("attempts", 0)) + 1,
        "created_at": (previous_entry or {}).get("created_at", _now()),
        "website_verified_at": _now(),
        "last_error": None,
    }
    _save(ledger_path, ledger)
    print(f"prepared: {version}")
    return "SENDING"


def send(ledger_path: Path, notice_path: Path) -> str:
    token, chat_id = _destination()
    if not token or not chat_id:
        raise RuntimeError("missing TELEGRAM_BOT_TOKEN or CONSENSUS_RADAR_TELEGRAM_CHAT_ID")
    notice = notice_path.read_text(encoding="utf-8").rstrip("\n")
    ledger = _load(ledger_path)
    destination_hash = hashlib.sha256(chat_id.encode("utf-8")).hexdigest()[:16]
    version = next((v for v in reversed(list(ledger["deliveries"].values()))
                    if v.get("status") == "SENDING" and v.get("content_version")
                    and v.get("destination_hash") == destination_hash), None)
    if not version:
        raise RuntimeError("no matching SENDING ledger entry")
    key = destination_hash + ":" + version["content_version"]
    keyboard = {"inline_keyboard": [[{"text": "📡 開啟 Consensus Radar", "url": SITE}]]}
    payload = json.dumps({
        "chat_id": chat_id,
        "text": notice,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": keyboard,
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        response_payload: dict[str, Any] | None = None
        for attempt in range(2):
            try:
                with urllib.request.urlopen(request, timeout=25) as response:
                    response_payload = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                if error.code == 429 and attempt == 0:
                    error_payload = json.loads(error.read().decode("utf-8") or "{}")
                    params = error_payload.get("parameters", {}) if isinstance(error_payload, dict) else {}
                    retry_after = min(10, max(1, int(params.get("retry_after", 1) or 1)))
                    time.sleep(retry_after)
                    continue
                version.update({"status": "BLOCKED" if 400 <= error.code < 500 else "UNKNOWN",
                                "last_error": f"http_{error.code}", "completed_at": _now()})
                _save(ledger_path, ledger)
                raise RuntimeError(f"Telegram API rejected or ambiguously failed (HTTP {error.code})") from error
            break
        if not isinstance(response_payload, dict) or response_payload.get("ok") is not True:
            code = response_payload.get("error_code") if isinstance(response_payload, dict) else None
            version.update({"status": "BLOCKED", "last_error": f"telegram_api_{code or 'rejected'}", "completed_at": _now()})
            _save(ledger_path, ledger)
            raise RuntimeError("Telegram API rejected the message")
        result = response_payload.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if not isinstance(message_id, int):
            version.update({"status": "UNKNOWN", "last_error": "missing_message_id", "completed_at": _now()})
            _save(ledger_path, ledger)
            raise RuntimeError("Telegram API response did not include message_id")
        version.update({"status": "SENT", "message_id": message_id, "sent_at": _now(), "last_error": None})
    except Exception as error:
        if version.get("status") == "SENDING":
            version.update({"status": "UNKNOWN", "last_error": type(error).__name__, "completed_at": _now()})
            _save(ledger_path, ledger)
        raise RuntimeError("Telegram delivery failed or is UNKNOWN; do not retry automatically") from error
    _save(ledger_path, ledger)
    print(f"sent: content_version={version['content_version']} message_id={message_id}")
    return "SENT"


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--previous", type=Path, required=True)
    p.add_argument("--current", type=Path, required=True)
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--notice", type=Path, required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--site-url", default=SITE)
    p.add_argument("--wait-seconds", type=int, default=0)
    s = sub.add_parser("send")
    s.add_argument("--ledger", type=Path, required=True)
    s.add_argument("--notice", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            result = prepare(args.previous, args.current, args.ledger, args.notice, args.commit, args.site_url, args.wait_seconds)
        else:
            result = send(args.ledger, args.notice)
        if result == "BLOCKED":
            return 2
        print(f"delivery_status={result}")
        return 0
    except Exception as error:
        print(f"delivery failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
