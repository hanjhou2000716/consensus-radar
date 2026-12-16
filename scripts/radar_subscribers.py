"""Private Telegram subscriptions. Only encrypted state leaves the runner."""
import base64
import hashlib
import html
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request

from .consensus_notification import content_version, episode_ids, WEBSITE_URL
from .publish_consensus_telegram import _verify_pages


def api(method, **kwargs):
    url = "https://api.telegram.org/bot" + os.environ["TELEGRAM_BOT_TOKEN"].strip() + "/" + method
    req = urllib.request.Request(url, json.dumps(kwargs).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            return json.load(exc)
        except ValueError:
            return {}
    except Exception:
        return {}


def result(reply):
    if reply.get("ok") is not True:
        raise RuntimeError("Telegram check failed, code " + str(reply.get("error_code", "unknown")))
    return reply["result"]


def process(state, updates):
    for update in updates:
        if update["update_id"] < state["offset"]:
            continue
        state["offset"] = update["update_id"] + 1
        msg = update.get("message", {})
        chat = msg.get("chat", {})
        if chat.get("type") != "private" or chat.get("id") != msg.get("from", {}).get("id"):
            continue
        key = str(chat["id"])
        command = (msg.get("text", "").split() or [""])[0].lower().removesuffix("@prstk_lab_bot")
        users = state["users"]
        if command == "/start":
            users.setdefault(key, {"seen": []})
        elif command == "/stop":
            users.pop(key, None)
        elif command != "/status":
            continue
        state["answers"][key] = key in users


def notice(data, added):
    lines = ["📡 Consensus Radar｜" + html.escape(data["meta"]["updatedAt"][:10])]
    for ep in data["episodes"]:
        if not episode_ids({"episodes": [ep]}) & added:
            continue
        name = next(c["name"] for c in data["creators"] if c["creator"] == ep["creator"])
        url = ep["sourceUrl"]
        if not url.startswith("https://"):
            raise ValueError("invalid source")
        part = f'\n<b>{html.escape(name)} {html.escape(ep["label"])}</b>\n{html.escape(ep["summary"][:280])}\n<a href="{html.escape(url)}">來源</a>'
        if sum(map(len, lines)) + len(part) > 3600:
            lines.append("其餘節目請見網站")
            break
        lines.append(part)
    return "\n".join(lines + [f'\n<a href="{WEBSITE_URL}">開啟 Consensus Radar</a>｜非投資建議'])


def deliver(key, user, text):
    args = dict(chat_id=int(key), text=text, parse_mode="HTML", disable_web_page_preview=True)
    old = user.get("message_id")
    if old:
        reply = api("editMessageText", message_id=old, **args)
        reason = reply.get("description", "").lower()
        if reply.get("error_code") == 400 and "message is not modified" in reason:
            return "unchanged"
        if reply.get("error_code") == 400 and ("message to edit not found" in reason or "message can't be edited" in reason):
            reply = api("sendMessage", **args)
    else:
        reply = api("sendMessage", **args)
    receipt = reply.get("result") or {}
    if (reply.get("ok") is True and isinstance(receipt, dict)
            and receipt.get("chat", {}).get("id") == int(key)
            and type(receipt.get("message_id")) is int and receipt["message_id"] > 0):
        user["message_id"] = receipt["message_id"]
        return "confirmed"
    if reply.get("error_code") == 403:
        return "blocked"
    if reply.get("error_code") == 429:
        return "retry"
    return "unknown"


def sync(state, data, save):
    for _ in range(10):
        batch = result(api("getUpdates", offset=state["offset"], limit=100, timeout=0))
        if not batch:
            break
        process(state, batch)
        save()
        if len(batch) < 100:
            break
    else:
        raise RuntimeError("Update backlog, resume before publishing")
    for key, active in list(state["answers"].items()):
        reply = api("sendMessage", chat_id=int(key), text=(
            "已訂閱 Consensus Radar，最新摘要會更新在同一則訊息。輸入 /stop 取消訂閱。" if active
            else "目前未訂閱 Consensus Radar。輸入 /start 即可訂閱。"))
        if reply.get("ok") is True or reply.get("error_code") == 403:
            del state["answers"][key]
        if reply.get("error_code") == 403:
            state["users"].pop(key, None)
    save()
    ids = episode_ids(data)
    counts = {}
    pending = {}
    for key, user in state["users"].items():
        if user.get("pending"):
            counts["unresolved"] = counts.get("unresolved", 0) + 1
            continue
        added = ids - set(user["seen"])
        if not added:
            continue
        if not user["seen"]:
            latest = max(e["date"] for e in data["episodes"])
            added = episode_ids({"episodes": [e for e in data["episodes"] if e["date"] == latest]})
        pending[key] = notice(data, added)
    keys = list(pending)
    for start in range(0, len(keys), 10):
        chunk = keys[start:start+10]
        for key in chunk:
            state["users"][key]["pending"] = content_version(data)
        save()
        for key in chunk:
            user = state["users"][key]
            status = deliver(key, user, pending[key])
            counts[status] = counts.get(status, 0) + 1
            if status == "blocked":
                del state["users"][key]
            elif status != "unknown":
                user.pop("pending")
                if status != "retry":
                    user["seen"] = sorted(ids)
            time.sleep(0.1)
        save()
    print("Subscribers:", len(state["users"]), "Delivery outcomes:", counts)
    if state["answers"] or any(counts.get(x) for x in ("retry", "unknown", "unresolved")):
        raise RuntimeError("Some deliveries need retry or receipt review")


def main():
    from cryptography.fernet import Fernet
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or result(api("getMe"))["username"].lower() != "prstk_lab_bot":
        raise RuntimeError("Missing token or incorrect bot")
    if result(api("getWebhookInfo"))["url"]:
        raise RuntimeError("Existing webhook detected, polling disabled")
    print("PRStK Lab Bot identity verified; no webhook")
    data = json.loads(Path("data.json").read_text(encoding="utf-8"))
    for _ in range(25):
        if _verify_pages(content_version(data)):
            break
        time.sleep(5)
    else:
        raise RuntimeError("Waiting for matched Pages content")
    cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("radar-v1:" + token).encode()).digest()))
    path = Path("../ledger/subscribers.enc")
    state = json.loads(cipher.decrypt(path.read_bytes())) if path.exists() else dict(offset=0, users={}, answers={})
    def save():
        if state == save.previous:
            return
        raw = json.dumps(state, sort_keys=True).encode()
        path.write_bytes(cipher.encrypt(raw) + b"\n")
        for command in (["add", "subscribers.enc"], ["-c", "user.name=github-actions[bot]",
                        "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                        "commit", "-m", "Sync encrypted subscription state"],
                        ["push", "origin", "HEAD:tg-consensus-delivery-ledger"]):
            subprocess.run(["git", "-C", "../ledger", *command], check=True)
        save.previous = json.loads(raw)
    save.previous = json.loads(json.dumps(state))
    sync(state, data, save)


if __name__ == "__main__":
    main()
