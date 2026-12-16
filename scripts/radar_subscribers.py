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

from .consensus_notification import content_version, episode_ids, render_keyboard, render_message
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


def _print_draft(data, reason):
    print(reason)
    print("可直接發布的 Telegram 摘要草稿：")
    print(render_message({}, data, selected_episodes=set()))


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


RENDERER_VERSION = "consensus-radar-v2.3"


def notice(previous, data, added):
    return render_message(previous, data, added)


def deliver(key, user, text, *, force_edit=False):
    args = dict(chat_id=int(key), text=text, parse_mode="HTML",
                disable_web_page_preview=True, reply_markup=render_keyboard())
    old = user.get("message_id")
    edit = bool(old) and force_edit
    if edit:
        reply = api("editMessageText", message_id=old, **args)
        reason = reply.get("description", "").lower()
        if reply.get("error_code") == 400 and "message is not modified" in reason:
            return "unchanged"
        if reply.get("error_code") == 400 and (
                "message to edit not found" in reason or "message can't be edited" in reason):
            reply = api("sendMessage", **args)
            edit = False
        elif reply.get("ok") is not True:
            return "retry" if reply.get("error_code") == 429 else (
                "blocked" if reply.get("error_code") == 403 else "unknown")
    else:
        reply = api("sendMessage", **args)
    receipt = reply.get("result") or {}
    if (reply.get("ok") is True and isinstance(receipt, dict)
            and receipt.get("chat", {}).get("id") == int(key)
            and type(receipt.get("message_id")) is int and receipt["message_id"] > 0):
        user["message_id"] = receipt["message_id"]
        return "edited" if edit else "sent"
    if reply.get("error_code") == 403:
        return "blocked"
    if reply.get("error_code") == 429:
        return "retry"
    return "unknown"


def sync(state, data, save, chats=None):
    reconcile(state, active_chats() if chats is None else chats)
    save()
    ids = episode_ids(data)
    counts = {}
    pending = {}
    for key, user in state["users"].items():
        if user.get("blocked") or user.get("pending"):
            if user.get("pending"):
                counts["unresolved"] = counts.get("unresolved", 0) + 1
            continue
        added = ids - set(user.get("seen", []))
        migrate = user.get("renderer_version") != RENDERER_VERSION
        correction = bool(user.get("snapshot")) and content_version(user["snapshot"]) != content_version(data)
        if not added and not migrate and not correction:
            continue
        # A same-batch editorial correction updates its own message. New episodes
        # form a new batch and get a fresh notification.
        if not added:
            selected = set()
            force_edit = True
        else:
            if not user.get("seen"):
                latest = max((e["date"] for e in data.get("episodes", [])), default="")
                added = episode_ids({"episodes": [e for e in data.get("episodes", []) if e.get("date") == latest]})
            selected = added
            force_edit = False
        previous = user.get("snapshot", {})
        notice_text = notice(previous, data, selected)
        if force_edit and not user.get("message_id"):
            counts["skipped_missing_message_id"] = counts.get("skipped_missing_message_id", 0) + 1
            if user.get("migration_blocked") != "missing_message_id":
                print("Manual migration required: missing Telegram message_id; no message sent. Draft:")
                print(notice_text)
                user["migration_blocked"] = "missing_message_id"
            continue
        user.pop("migration_blocked", None)
        pending[key] = (notice_text, force_edit, sorted(ids))
    save()
    for start in range(0, len(pending), 10):
        keys = list(pending)[start:start+10]
        for key in keys:
            state["users"][key]["pending"] = content_version(data)
        save()
        for key in keys:
            user = state["users"][key]
            text, force_edit, all_ids = pending[key]
            status = deliver(key, user, text, force_edit=force_edit)
            counts[status] = counts.get(status, 0) + 1
            if status == "blocked":
                user.pop("pending", None)
                user["blocked"] = True
            elif status in {"sent", "edited", "unchanged"}:
                user.pop("pending", None)
                user.pop("new_batch_pending", None)
                user["seen"] = all_ids
                user["snapshot"] = data
                user["renderer_version"] = RENDERER_VERSION
            elif status == "retry":
                user.pop("pending", None)
            time.sleep(0.1)
        save()
    print("Subscribers:", len(state["users"]), "Delivery outcomes:", counts)
    if any(counts.get(x) for x in ("retry", "unknown", "unresolved")):
        raise RuntimeError("Some deliveries need retry or receipt review")


def main():
    data = json.loads(Path("data.json").read_text(encoding="utf-8"))
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        _print_draft(data, "blocked: missing TELEGRAM_BOT_TOKEN; no Telegram message sent")
        raise RuntimeError("Telegram Bot credential missing; draft printed")
    try:
        bot_info = result(api("getMe"))
    except RuntimeError:
        _print_draft(data, "blocked: Telegram Bot authentication failed; no Telegram message sent")
        raise RuntimeError("Telegram Bot authentication failed; draft printed") from None
    if str(bot_info.get("username", "")).lower() != "prstk_lab_bot":
        _print_draft(data, "blocked: configured Bot is not PRStK Lab Bot; no Telegram message sent")
        raise RuntimeError("Incorrect Telegram Bot; draft printed")
    try:
        info = result(api("getWebhookInfo"))
    except RuntimeError:
        _print_draft(data, "blocked: cannot verify the shared Webhook; no Telegram message sent")
        raise RuntimeError("Shared Telegram Webhook could not be verified; draft printed") from None
    if not info.get("url"):
        _print_draft(data, "blocked: shared Webhook is missing; no Telegram message sent")
        raise RuntimeError("Shared webhook missing; refusing to poll or publish")
    print("Bot verified, shared webhook retained; Detector path:",
          urllib.parse.urlsplit(info["url"]).path.rstrip("/") == "/api/telegram-webhook")
    for _ in range(25):
        try:
            if _verify_pages(content_version(data)):
                break
        except Exception:
            pass
        time.sleep(5)
    else:
        _print_draft(data, "blocked: GitHub Pages is not serving the current revision; no Telegram message sent")
        raise RuntimeError("Waiting for matched Pages content; draft printed")
    try:
        chats = active_chats()
    except RuntimeError:
        _print_draft(data, "blocked: active subscriber destinations cannot be verified; no Telegram message sent")
        raise RuntimeError("Cannot verify active Telegram destinations; draft printed") from None
    if not chats:
        _print_draft(data, "blocked: no active Telegram subscriber destination; no Telegram messages sent")
        return
    from cryptography.fernet import Fernet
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
    sync(state, data, save, chats=chats)


if __name__ == "__main__":
    main()
