"""Private Telegram subscriptions. Only encrypted state leaves the runner.

Production --release sends the daily full digest: one integrated message per
weekday at/after 10:30 Asia/Taipei with all four creators (including carried
episodes), direction versus yesterday, named consensus, conflicts, sectors
and tomorrow's watch, deduplicated by the daily:<date> receipt. A push-triggered run that lands
within 12 minutes before 10:30 waits in-run until 10:30 instead of relying
on the scheduled run, which GitHub can delay or drop (2026-12-23: data
synced 10:26, gate deferred to the 10:30 schedule, schedule never ran).
The --daily CLI sends the same digest.
"""
import base64
import hashlib
import html
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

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


def notice(previous, data, added, daily=False):
    return render_message(previous, data, added, daily=daily)


def deliver(key, user, text):
    args = dict(chat_id=int(key), text=text, parse_mode="HTML",
                disable_web_page_preview=True, reply_markup=render_keyboard())
    reply = api("sendMessage", **args)
    receipt = reply.get("result") or {}
    if (reply.get("ok") is True and isinstance(receipt, dict)
            and receipt.get("chat", {}).get("id") == int(key)
            and type(receipt.get("message_id")) is int and receipt["message_id"] > 0):
        user["message_id"] = receipt["message_id"]
        return "sent"
    if reply.get("error_code") == 403:
        return "blocked"
    if reply.get("error_code") == 429:
        return "retry"
    return "unknown"


def release_ids(previous, data):
    latest = {}
    for e in previous["episodes"]:
        latest[e["creator"]] = max(latest.get(e["creator"], ""), e["date"])
    return episode_ids({"episodes": [
        e for e in data["episodes"] if e["date"] > latest.get(e["creator"], "")
    ]}) - episode_ids(previous)


def daily_gate(data, now, event_name):
    """Return a skip reason for the production daily digest, or None to send.

    The digest is a weekday 10:30 Asia/Taipei report built from that day's
    episodes. Push-triggered invocations before 10:30 wait for the scheduled
    run; later invocations (schedule, manual dispatch, or a late push) send
    the daily full digest once, deduplicated by the daily:<date> receipt.
    """
    if now.weekday() >= 5:
        return "weekend; no daily digest"
    today = now.date().isoformat()
    if str(data.get("meta", {}).get("updatedAt", ""))[:10] != today:
        return "data.json is not updated today; no daily digest"
    # 2026-12-29 user decision: Jenny missing today's episode must not block
    # the digest (noted in the message instead); Yutinghao's same-day
    # episode is the required anchor so an all-stale board never sends.
    if not any(e.get("creator") == "yutinghao" and str(e.get("date", "")) == today
               for e in data.get("episodes", [])):
        return "no yutinghao episode dated today; no daily digest"
    if event_name == "workflow_run" and (now.hour, now.minute) < (10, 30):
        return "before 10:30 Asia/Taipei; waiting for the scheduled daily digest"
    return None


MAX_DIGEST_WAIT_SECONDS = 720


def digest_wait_seconds(now):
    """Seconds to wait in-run until 10:30:05 Asia/Taipei, or 0 to not wait.

    Only a short wait is taken (job timeout is 15 minutes); an early-morning
    sync still defers to the scheduled run. Waiting in-run removes the
    single point of failure where the 10:30 schedule run is dropped.
    """
    target = now.replace(hour=10, minute=30, second=5, microsecond=0)
    wait = (target - now).total_seconds()
    return wait if 0 < wait <= MAX_DIGEST_WAIT_SECONDS else 0


def direction_basis(previous, data, history_points):
    """Previous-day basis for the digest's direction change line.

    Prefer the validated parent revision when it predates today; otherwise
    (e.g. a same-day fix commit) fall back to the last recorded direction
    point before today so the change line still shows yesterday's score.
    """
    today = str(data.get("overview", {}).get("asOf", ""))[:10]
    previous_as_of = str(previous.get("overview", {}).get("asOf", ""))[:10]
    if previous_as_of and previous_as_of < today:
        return previous
    earlier = [p for p in history_points
               if str(p.get("date", ""))[:10] < today
               and isinstance(p.get("score"), (int, float))]
    if not earlier:
        return {}
    point = max(earlier, key=lambda p: str(p["date"]))
    return {"overview": {"directionScore": point["score"],
                         "asOf": str(point["date"])[:10]},
            "episodes": [], "cards": [], "creators": []}


def daily_plan(previous, data, history_points, now, event_name=""):
    """Plan the production --release send: daily full digest, never a
    new-episodes-only notice. Returns (skip_reason, daily_date, basis)."""
    skip = daily_gate(data, now, event_name)
    if skip:
        return skip, None, None
    return None, now.date().isoformat(), direction_basis(previous, data, history_points)


def sync(state, data, save, chats=None, daily_date=None, release=None, basis=None):
    reconcile(state, active_chats() if chats is None else chats)
    save()
    ids = episode_ids(data)
    if release is not None:
        today = data["meta"]["updatedAt"][:10]
        todays_ids = episode_ids({"episodes": [e for e in data["episodes"] if e["date"] == today]})
        selected = release_ids(release, data) & todays_ids
        rendered = {}
    daily_text = None
    if daily_date and basis is not None:
        daily_text = notice(basis, data, set(), daily=True)
        print("Daily digest", daily_date, content_version(data), daily_text, sep="\n")
    counts = {}
    pending = {}
    for key, user in state["users"].items():
        if user.get("blocked") or user.get("pending"):
            if user.get("pending"):
                counts["unresolved"] = counts.get("unresolved", 0) + 1
            continue
        added = ids - set(user.get("seen", []))
        version = content_version(data)
        previous = user.get("snapshot", {})
        daily_key = f"daily:{daily_date}" if daily_date else None
        if daily_key:
            if daily_key in user.get("receipts", {}):
                continue
            # One message per Taipei date, whatever path sent it. A same-day
            # legacy content-version notice (snapshot dated today with a
            # confirmed receipt) already counts as today's message; record
            # the daily receipt and never send a second one that day.
            snapshot_date = str(previous.get("overview", {}).get("asOf", ""))[:10]
            if snapshot_date == daily_date and user.get("message_id"):
                user.setdefault("receipts", {})[daily_key] = user["message_id"]
                continue
        elif version in user.get("receipts", {}) or (previous and content_version(previous) == version):
            continue
        elif release is not None and user.get("message_id") and \
                str(previous.get("overview", {}).get("asOf", ""))[:10] == today:
            # One message per Taipei date on the release path too: a
            # same-day snapshot with a confirmed receipt already counts
            # as today's message, even if a maintenance revision landed
            # after it. Record the daily receipt and send no second one.
            user.setdefault("receipts", {})[f"daily:{today}"] = user["message_id"]
            continue
        if not daily_key and not added and not previous:
            continue
        if daily_text is not None:
            pending[key] = (daily_text, sorted(ids))
            continue
        if release is not None:
            # A code or price commit may land between validation and 10:30.
            # Only a confirmed prior snapshot can establish an outstanding
            # episode in that case. Never bootstrap from historical episodes.
            baseline = release
            fresh = selected
            if not fresh and previous and user.get("message_id"):
                baseline = previous
                fresh = release_ids(previous, data) & todays_ids
            unseen = fresh & added
            if unseen:
                cache_key = (content_version(baseline), tuple(sorted(unseen)))
                if cache_key not in rendered:
                    rendered[cache_key] = notice(baseline, data, unseen)
                    print("Validated Pages release", version, sorted(unseen),
                          rendered[cache_key], sep="\n")
                pending[key] = (rendered[cache_key], sorted(ids))
            continue
        selected = added
        if not user.get("seen"):
            latest = max((e["date"] for e in data.get("episodes", [])), default="")
            selected = episode_ids({"episodes": [e for e in data.get("episodes", []) if e["date"] == latest]})
        notice_text = notice(previous, data, selected, daily=bool(daily_key))
        pending[key] = (notice_text, sorted(ids))
    save()
    for start in range(0, len(pending), 10):
        keys = list(pending)[start:start+10]
        for key in keys:
            state["users"][key]["pending"] = (f"daily:{daily_date}" if daily_date
                                              else content_version(data))
        save()
        for key in keys:
            user = state["users"][key]
            text, all_ids = pending[key]
            user["message_id_before_send"] = user.get("message_id")
            status = deliver(key, user, text)
            counts[status] = counts.get(status, 0) + 1
            if status == "blocked":
                user.pop("pending", None)
                user["blocked"] = True
            elif status == "sent":
                receipts = user.setdefault("receipts", {})
                if user.get("snapshot") and user.get("message_id_before_send"):
                    receipts.setdefault(content_version(user["snapshot"]), user["message_id_before_send"])
                receipts[user["pending"]] = user["message_id"]
                user.pop("message_id_before_send", None)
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


# User decision 2026-12-22: Taiwan/US market holidays 2026-12-25 and
# 2027-01-01 pause the Radar Telegram digest for the day (morning report
# in the detector repo still sends). Gate every entry path, not just
# --daily, so a schedule or release trigger cannot send on those dates.
HOLIDAY_PAUSED_DATES = frozenset({"2026-12-25", "2027-01-01"})


def holiday_paused(now=None):
    local = now or datetime.now(ZoneInfo("Asia/Taipei"))
    return local.date().isoformat() in HOLIDAY_PAUSED_DATES


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--daily", action="store_true",
                        help="fixed Mon-Fri 10:30 Asia/Taipei digest; send once per Taipei date")
    parser.add_argument("--release", type=Path)
    args = parser.parse_args([] if argv is None else argv)
    if holiday_paused():
        print("Daily digest skipped: holiday pause (2026-12-25 / 2027-01-01)")
        return 0
    data = json.loads(Path("data.json").read_text(encoding="utf-8"))
    history_path = Path("direction-history.json")
    history = (json.loads(history_path.read_text(encoding="utf-8")).get("points", [])
               if history_path.exists() else [])
    release = None
    daily_date = None
    basis = None
    if args.release:
        previous = json.loads(args.release.read_text(encoding="utf-8"))
        now = datetime.now(ZoneInfo("Asia/Taipei"))
        skip, daily_date, basis = daily_plan(
            previous, data, history, now, os.environ.get("GITHUB_EVENT_NAME", ""))
        if skip and "before 10:30" in skip:
            wait = digest_wait_seconds(now)
            if wait:
                print(f"Waiting {wait:.0f}s in-run until 10:30 Asia/Taipei "
                      "instead of relying on the scheduled run")
                time.sleep(wait)
                now = datetime.now(ZoneInfo("Asia/Taipei"))
                skip, daily_date, basis = daily_plan(
                    previous, data, history, now,
                    os.environ.get("GITHUB_EVENT_NAME", ""))
        if skip:
            print("Daily digest skipped:", skip)
            return
    elif args.daily:
        daily_date = datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()
        basis = direction_basis({}, data, history)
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
    sync(state, data, save, chats=chats, daily_date=daily_date, release=release,
         basis=basis)
    if daily_date or release is not None:
        saved = json.loads(cipher.decrypt(path.read_bytes()))
        key = f"daily:{daily_date}" if daily_date else content_version(data)
        confirmed = sum(type(u.get("receipts", {}).get(key)) is int
                        for u in saved["users"].values())
        print("Encrypted ledger receipt count:", confirmed, "of", len(chats),
              "version:", key, "commit:", subprocess.check_output(
                  ["git", "-C", "../ledger", "rev-parse", "HEAD"], text=True).strip())


if __name__ == "__main__":
    main(sys.argv[1:])
