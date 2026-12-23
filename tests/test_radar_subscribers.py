import io
import os
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from contextlib import redirect_stdout
from unittest.mock import patch
from scripts import radar_subscribers as bot


class TestSubscriptions(unittest.TestCase):
    def test_shared_status_and_reactivation(self):
        state = {"users": {"7":{"seen":["a"]}, "8":{"blocked":True, "started":"old"}}}
        bot.reconcile(state, {"8":"old"})
        self.assertNotIn("7", state["users"])
        self.assertTrue(state["users"]["8"]["blocked"])
        bot.reconcile(state, {"8":"new"})
        self.assertFalse(state["users"]["8"].get("blocked"))
        state["users"]["8"]["message_id"] = 9
        bot.reconcile(state, {"8":"new"})
        self.assertEqual(state["users"]["8"]["message_id"], 9)

    @patch.object(bot, "active_chats", side_effect=RuntimeError("offline"))
    @patch.object(bot, "api")
    def test_no_polling_on_source_failure(self, api, lookup):
        state = {"users":{"7":{"seen":[]}}}
        with self.assertRaises(RuntimeError):
            bot.sync(state, {}, lambda: None)
        api.assert_not_called()
        self.assertIn("7", state["users"])

    @patch.object(bot, "api")
    def test_receipts(self, api):
        user = dict(message_id=2)
        api.side_effect = [{"ok":True,"result":{"message_id":3,"chat":{"id":7}}}, {}, {"error_code":403}]
        self.assertEqual(bot.deliver("7", user, "hello"), "sent")
        self.assertEqual(user["message_id"], 3)
        self.assertEqual(api.call_args_list[0].kwargs["reply_markup"], bot.render_keyboard())
        self.assertEqual(bot.deliver("7", user, "hello"), "unknown")
        self.assertEqual(bot.deliver("7", user, "hello"), "blocked")
        self.assertEqual([c.args[0] for c in api.call_args_list],
                         ["sendMessage"] * 3)

    @patch.object(bot, "active_chats", return_value={"7":"a","8":"b"})
    @patch.object(bot, "deliver", side_effect=["blocked","sent"])
    def test_isolated_and_deduplicated(self, deliver, api):
        s = dict(offset=0, answers={}, users={"7":{"seen":[]}, "8":{"seen":[],"message_id":17}})
        data = bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8"))
        for _ in range(2):
            bot.sync(s, data, lambda: None)
        self.assertEqual(deliver.call_count, 2)
        self.assertTrue(s["users"]["7"]["blocked"])
        self.assertTrue(s["users"]["8"]["seen"])


    @patch.object(bot, "active_chats", return_value={"7": "a"})
    @patch.object(bot, "deliver")
    def test_no_replay_without_snapshot(self, deliver, _lookup):
        data = bot.json.loads(bot.Path("data.json").read_text())
        state = {"users": {"7": {"seen": sorted(bot.episode_ids(data))}}}
        bot.sync(state, data, lambda: None)
        deliver.assert_not_called()

    def test_missing_bot_token_prints_draft_without_api_call(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": ""}, clear=True), redirect_stdout(output):
            with self.assertRaisesRegex(RuntimeError, "credential missing"):
                bot.main()
        self.assertIn("missing TELEGRAM_BOT_TOKEN", output.getvalue())
        self.assertIn("可直接發布的 Telegram 摘要草稿", output.getvalue())
        self.assertIn("📡 <b>Consensus Radar", output.getvalue())

    def test_no_active_subscriber_destination_prints_draft_without_sending(self):
        output = io.StringIO()
        replies = [
            {"ok": True, "result": {"username": "PRStK_Lab_bot"}},
            {"ok": True, "result": {"url": "https://example.test/api/telegram-webhook"}},
        ]
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test-token"}, clear=True), \
             patch.object(bot, "_verify_pages", return_value=True), \
             patch.object(bot, "active_chats", return_value={}), \
             patch.object(bot, "api", side_effect=replies) as api, \
             redirect_stdout(output):
            bot.main()
        self.assertEqual(api.call_count, 2)
        self.assertIn("no active Telegram subscriber destination", output.getvalue())
        self.assertIn("可直接發布的 Telegram 摘要草稿", output.getvalue())


    @patch.object(bot, "active_chats", return_value={"7": "a"})
    @patch.object(bot, "api", return_value={"ok":True,"result":{"message_id":100,"chat":{"id":7}}})
    def test_correction_appends_once(self, api, _lookup):
        data = bot.json.loads(bot.Path("data.json").read_text())
        previous = bot.json.loads(bot.json.dumps(data))
        previous["creators"][0]["telegramBrief"] = "舊版"
        user = dict(seen=sorted(bot.episode_ids(data)), snapshot=previous, message_id=99)
        state = {"users":{"7":user}}
        for current in (previous, data, data, previous):
            bot.sync(state, current, lambda: None)
        self.assertEqual(api.call_count, 1)
        self.assertEqual(api.call_args.args[0], "sendMessage")
        self.assertEqual(user["receipts"][bot.content_version(data)], 100)

    @patch.object(bot, "active_chats", return_value={"7": "a"})
    @patch.object(bot, "api", return_value={"ok":True,"result":{"message_id":101,"chat":{"id":7}}})
    def test_daily_digest_sends_once_per_date_even_if_unchanged(self, api, _lookup):
        data = bot.json.loads(bot.Path("data.json").read_text())
        user = dict(seen=sorted(bot.episode_ids(data)), snapshot=data, message_id=99,
                    receipts={bot.content_version(data): 99})
        state = {"users": {"7": user}}
        bot.sync(state, data, lambda: None, daily_date="2026-12-18")
        bot.sync(state, data, lambda: None, daily_date="2026-12-18")
        self.assertEqual(api.call_count, 1)
        self.assertEqual(user["receipts"]["daily:2026-12-18"], 101)
        text = api.call_args.kwargs["text"]
        for label in ("游庭皓", "財女珍妮", "股癌", "老余"):
            self.assertIn(label, text)
        bot.sync(state, data, lambda: None, daily_date="2026-12-21")
        self.assertEqual(api.call_count, 2)

    @patch.object(bot, "api", return_value={"ok": True, "result": {"message_id": 102, "chat": {"id": 7}}})
    def test_release_limits_stale_subscriber_to_new_sources(self, api):
        data = bot.json.loads(bot.Path("data.json").read_text())
        previous = bot.json.loads(bot.json.dumps(data))
        previous["episodes"].pop(0)
        state = {"users": {}}
        for base in (data, previous, previous):
            bot.sync(state, data, lambda: None, chats={"7": "a"}, release=base)
        self.assertEqual(api.call_count, 1)
        self.assertEqual(api.call_args.args[0], "sendMessage")
        message = api.call_args.kwargs["text"]
        self.assertIn(data["episodes"][0]["sourceUrl"], message)
        self.assertEqual(message.count('<a href='), 1)
        for c in data["creators"]:
            self.assertEqual(c["telegramBrief"] in message, c["creator"] == data["episodes"][0]["creator"])
        self.assertEqual(state["users"]["7"]["receipts"][bot.content_version(data)], 102)

    def test_daily_gate_waits_for_1030_on_push_trigger(self):
        data = bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8"))
        today = data["meta"]["updatedAt"][:10]
        year, month, day = (int(part) for part in today.split("-"))
        # Use a Monday with the same month/day shape via the data date itself;
        # gate weekday behaviour is checked separately below.
        early = datetime(year, month, day, 10, 18, tzinfo=ZoneInfo("Asia/Taipei"))
        on_time = datetime(year, month, day, 10, 30, tzinfo=ZoneInfo("Asia/Taipei"))
        if early.weekday() < 5:
            self.assertIn("waiting", bot.daily_gate(data, early, "workflow_run"))
            self.assertIsNone(bot.daily_gate(data, on_time, "workflow_run"))
            self.assertIsNone(bot.daily_gate(data, on_time, "schedule"))
            self.assertIsNone(bot.daily_gate(data, early, "workflow_dispatch"))
        stale = bot.json.loads(bot.json.dumps(data))
        stale["meta"]["updatedAt"] = "2000-01-03T10:16:17+08:00"
        monday = datetime(2026, 12, 21, 10, 30, tzinfo=ZoneInfo("Asia/Taipei"))
        self.assertIn("not updated today", bot.daily_gate(stale, monday, "schedule"))
        saturday = datetime(2026, 12, 26, 10, 30, tzinfo=ZoneInfo("Asia/Taipei"))
        self.assertIn("weekend", bot.daily_gate(data, saturday, "schedule"))

    def test_digest_wait_seconds(self):
        tz = ZoneInfo("Asia/Taipei")
        # 2026-12-23 incident shape: validated 10:27, schedule never ran.
        self.assertEqual(
            bot.digest_wait_seconds(datetime(2026, 12, 23, 10, 27, tzinfo=tz)), 185)
        self.assertEqual(
            bot.digest_wait_seconds(datetime(2026, 12, 23, 10, 20, 10, tzinfo=tz)), 595)
        # 12-minute window: a sync validated at 10:19 still waits in-run.
        self.assertEqual(
            bot.digest_wait_seconds(datetime(2026, 12, 23, 10, 19, tzinfo=tz)), 665)
        # Too early to hold the job, or already past the slot: do not wait.
        self.assertEqual(
            bot.digest_wait_seconds(datetime(2026, 12, 23, 10, 17, tzinfo=tz)), 0)
        self.assertEqual(
            bot.digest_wait_seconds(datetime(2026, 12, 23, 10, 30, 10, tzinfo=tz)), 0)
        self.assertEqual(
            bot.digest_wait_seconds(datetime(2026, 12, 23, 9, 0, tzinfo=tz)), 0)

    def test_direction_basis_falls_back_to_history(self):
        data = {"overview": {"asOf": "2026-12-21", "directionScore": 57}}
        same_day = {"overview": {"asOf": "2026-12-21", "directionScore": 57}}
        points = [{"date": "2026-12-18", "score": 30},
                  {"date": "2026-12-21", "score": 57}]
        basis = bot.direction_basis(same_day, data, points)
        self.assertEqual(basis["overview"], {"directionScore": 30, "asOf": "2026-12-18"})
        parent = {"overview": {"asOf": "2026-12-18", "directionScore": 30}}
        self.assertIs(bot.direction_basis(parent, data, points), parent)

    @patch.object(bot, "api", return_value={"ok": True, "result": {"message_id": 103, "chat": {"id": 7}}})
    def test_daily_basis_sends_complete_digest_once_after_release_notice(self, api):
        data = bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8"))
        # One per day: a subscriber who already received a same-day legacy
        # notice gets no second message; the daily receipt is backfilled.
        user = dict(seen=sorted(bot.episode_ids(data)), snapshot=data, message_id=99,
                    receipts={bot.content_version(data): 99})
        state = {"users": {"7": user}}
        basis = {"overview": {"directionScore": 30, "asOf": "2026-12-18"},
                 "episodes": [], "cards": [], "creators": []}
        for _ in range(2):
            bot.sync(state, data, lambda: None, chats={"7": "a"},
                     daily_date=data["overview"]["asOf"], basis=basis)
        self.assertEqual(api.call_count, 0)
        self.assertEqual(user["receipts"][f"daily:{data['overview']['asOf']}"], 99)
        # A subscriber with no same-day message gets the complete digest
        # exactly once with all four creators.
        user = dict(seen=[], snapshot={}, receipts={})
        state = {"users": {"7": user}}
        for _ in range(2):
            bot.sync(state, data, lambda: None, chats={"7": "a"},
                     daily_date=data["overview"]["asOf"], basis=basis)
        self.assertEqual(api.call_count, 1)
        text = api.call_args.kwargs["text"]
        for label in ("游庭皓", "財女珍妮", "股癌", "老余", "明日看",
                      "共識榜", "分歧", "族群"):
            self.assertIn(label, text)
        self.assertEqual(text.count("Consensus Radar"), 1)
        self.assertEqual(text.count("10:30"), 1)
        self.assertEqual(user["receipts"][f"daily:{data['overview']['asOf']}"], 103)

    @patch.object(bot, "api", return_value={"ok": True, "result": {"message_id": 105, "chat": {"id": 7}}})
    def test_release_plan_is_daily_full_digest_not_new_episodes_only(self, api):
        # Production --release must plan the integrated daily digest (all
        # four creators, 10:30 stamp, tomorrow watch), deduplicated by the
        # daily:<date> receipt even for a subscriber who already received a
        # same-day notice. A same-day previous revision takes yesterday's
        # direction basis from history.
        data = bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8"))
        today = data["meta"]["updatedAt"][:10]
        year, month, day = (int(part) for part in today.split("-"))
        now = datetime(year, month, day, 10, 35, tzinfo=ZoneInfo("Asia/Taipei"))
        if now.weekday() >= 5:
            self.skipTest("data.json date is a weekend; gate covered elsewhere")
        history = [{"date": "2000-01-03", "score": 30},
                   {"date": today, "score": data["overview"]["directionScore"]}]
        skip, daily_date, basis = bot.daily_plan(data, data, history, now, "workflow_run")
        self.assertIsNone(skip)
        self.assertEqual(daily_date, today)
        self.assertEqual(basis["overview"]["directionScore"], 30)
        # Empty previous (the --daily path) also falls back to history.
        self.assertEqual(bot.direction_basis({}, data, history)["overview"]["directionScore"], 30)
        # Already received a same-day legacy notice: one per day, no second.
        user = dict(seen=sorted(bot.episode_ids(data)), snapshot=data, message_id=99,
                    receipts={bot.content_version(data): 99})
        state = {"users": {"7": user}}
        for _ in range(2):
            bot.sync(state, data, lambda: None, chats={"7": "a"},
                     daily_date=daily_date, basis=basis)
        self.assertEqual(api.call_count, 0)
        self.assertEqual(user["receipts"][f"daily:{today}"], 99)
        # A subscriber with no same-day message gets the full digest once.
        user = dict(seen=[], snapshot={}, receipts={})
        state = {"users": {"7": user}}
        for _ in range(2):
            bot.sync(state, data, lambda: None, chats={"7": "a"},
                     daily_date=daily_date, basis=basis)
        self.assertEqual(api.call_count, 1)
        text = api.call_args.kwargs["text"]
        for label in ("游庭皓", "財女珍妮", "股癌", "老余", "明日看", "共識榜"):
            self.assertIn(label, text)
        self.assertEqual(text.count("Consensus Radar"), 1)
        self.assertEqual(text.count("10:30"), 1)
        self.assertEqual(user["receipts"][f"daily:{today}"], 105)

    @patch.object(bot, "api", return_value={"ok": True, "result": {"message_id": 104, "chat": {"id": 7}}})
    def test_deferred_release_after_same_day_maintenance(self, api):
        current = bot.json.loads(bot.Path("data.json").read_text())
        previous = bot.json.loads(bot.json.dumps(current))
        today = current["meta"]["updatedAt"][:10]
        previous["episodes"] = [e for e in current["episodes"] if e["date"] < today]
        # One per day: the snapshot is dated today with a confirmed
        # message_id, so today's message already went out and a same-day
        # maintenance release must not send a second one.
        user = dict(seen=sorted(bot.episode_ids(previous)), snapshot=previous, message_id=99)
        state = {"users": {"7": user}}
        for _ in range(2):
            bot.sync(state, current, lambda: None, chats={"7": "a", "8": "b"}, release=current)
        api.assert_not_called()
        self.assertEqual(user["receipts"][f"daily:{today}"], 99)
        # A subscriber whose last confirmed message predates today still
        # receives the deferred release exactly once.
        previous["overview"]["asOf"] = (
            datetime.fromisoformat(today) - timedelta(days=1)).date().isoformat()
        user = dict(seen=sorted(bot.episode_ids(previous)), snapshot=previous, message_id=99)
        state = {"users": {"7": user}}
        for _ in range(2):
            bot.sync(state, current, lambda: None, chats={"7": "a", "8": "b"}, release=current)
        api.assert_called_once()
        self.assertEqual(api.call_args.kwargs["chat_id"], 7)
        self.assertEqual(user["receipts"][bot.content_version(current)], 104)
        text = api.call_args.kwargs["text"]
        changed = {e["creator"] for e in current["episodes"] if e["date"] == today}
        self.assertEqual(text.count("<a href="), len(changed))
        for c in current["creators"]:
            self.assertEqual(c["telegramBrief"] in text, c["creator"] in changed)


class TestHolidayPause(unittest.TestCase):
    def test_holiday_pause_dates(self):
        tz = ZoneInfo("Asia/Taipei")
        self.assertTrue(bot.holiday_paused(datetime(2026, 12, 25, 10, 30, tzinfo=tz)))
        self.assertTrue(bot.holiday_paused(datetime(2027, 1, 1, 10, 30, tzinfo=tz)))
        self.assertFalse(bot.holiday_paused(datetime(2026, 12, 24, 10, 30, tzinfo=tz)))
        self.assertFalse(bot.holiday_paused(datetime(2026, 12, 28, 10, 30, tzinfo=tz)))

    def test_main_returns_zero_without_sending_on_holiday(self):
        tz = ZoneInfo("Asia/Taipei")
        with patch.object(bot, "holiday_paused", return_value=True), \
                patch.object(bot, "api") as api, redirect_stdout(io.StringIO()):
            self.assertEqual(bot.main(["--daily"]), 0)
            self.assertEqual(bot.main(["--release", "previous.json"]), 0)
        api.assert_not_called()
