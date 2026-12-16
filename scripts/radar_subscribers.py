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
import urllib.parse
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


def active_chats():
    endpoint = "https://jpsohtutyaondeyvcjls.supabase.co/functions/v1/radar-active-chats"
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"audience": endpoint})
    try:
        request = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
        with urllib.request.urlopen(request, timeout=15) as response:
            jwt = json.load(response)["value"]
        request = urllib.request.Request(endpoint, data=b"", headers={"Authorization": "Bearer " + jwt})
        with urllib.request.urlopen(request, timeout=25) as response:
            rows = json.load(response)
        if not isinstance(rows, list):
            raise ValueError()
        chats = {}
        for key, started in rows:
            if not (isinstance(key, str) and key.isascii() and key.isdigit()
                    and int(key) > 0 and isinstance(started, str) and key not in chats):
                raise ValueError()
            chats[key] = started
        return chats
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"Subscriber authentication or lookup failed: HTTP {err.code}") from None
    except Exception:
        raise RuntimeError("Cannot verify subscription list") from None


def reconcile(state, chats):
    users = {}
    for key, started in chats.items():
        user = state["users"].get(key, {"seen": []})
        if user.get("blocked") and user.get("started") != started:
            user = {"seen": []}
        user["started"] = started
        users[key] = user
    state["users"] = users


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
    reconcile(state, active_chats())
    save()
    ids = episode_ids(data)
    counts = {}
    pending = {}
    for key, user in state["users"].items():
        if user.get("blocked"):
            continue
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
                user.pop("pending")
                user["blocked"] = True
            elif status != "unknown":
                user.pop("pending")
                if status != "retry":
                    user["seen"] = sorted(ids)
            time.sleep(0.1)
        save()
    print("Subscribers:", len(state["users"]), "Delivery outcomes:", counts)
    if any(counts.get(x) for x in ("retry", "unknown", "unresolved")):
        raise RuntimeError("Some deliveries need retry or receipt review")


def main():
    from cryptography.fernet import Fernet
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or result(api("getMe"))["username"].lower() != "prstk_lab_bot":
        raise RuntimeError("Missing token or incorrect bot")
    info = result(api("getWebhookInfo"))
    if not info.get("url"):
        raise RuntimeError("Shared webhook missing; refusing to poll or publish")
    print("Bot verified, shared webhook retained; Detector path:",
          urllib.parse.urlsplit(info["url"]).path.rstrip("/") == "/api/telegram-webhook")
    data = json.loads(Path("data.json").read_text(encoding="utf-8"))
    for _ in range(25):
        if _verify_pages(content_version(data)):
            break
        time.sleep(5)
    else:
        raise RuntimeError("Waiting for matched Pages content")
    cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("radar-v1:" + token).encode()).digest()))
    path = Path("../ledger/subscribers.enc")
    state = json.loads(cipher.decrypt(path.read_bytes())) if path.exists() else dict(users={})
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
