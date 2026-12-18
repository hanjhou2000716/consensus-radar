import io
import os
import unittest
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
