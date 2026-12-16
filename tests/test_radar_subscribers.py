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
        api.side_effect = [{"error_code":400,"description":"message to edit not found"},
                           {"ok":True,"result":{"message_id":3,"chat":{"id":7}}}, {}, {"error_code":403}]
        self.assertEqual(bot.deliver("7", user, "hello", force_edit=True), "sent")
        self.assertEqual(user["message_id"], 3)
        self.assertEqual(api.call_args_list[1].kwargs["reply_markup"], bot.render_keyboard())
        self.assertEqual(bot.deliver("7", user, "hello", force_edit=True), "unknown")
        self.assertEqual(bot.deliver("7", user, "hello", force_edit=True), "blocked")
        self.assertEqual([c.args[0] for c in api.call_args_list],
                         ["editMessageText","sendMessage","editMessageText","editMessageText"])

    @patch.object(bot, "active_chats", return_value={"7":"a","8":"b"})
    @patch.object(bot, "deliver", side_effect=["blocked","sent"])
    def test_isolated_and_deduplicated(self, deliver, api):
        s = dict(offset=0, answers={}, users={"7":{"seen":[]}, "8":{"seen":[]}})
        data = bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8"))
        for _ in range(2):
            bot.sync(s, data, lambda: None)
        self.assertEqual(deliver.call_count, 2)
        self.assertTrue(s["users"]["7"]["blocked"])
        self.assertTrue(s["users"]["8"]["seen"])


    @patch.object(bot, "active_chats", return_value={"7": "a"})
    @patch.object(bot, "deliver")
    def test_missing_message_id_stops_migration_and_prints_draft(self, deliver, _lookup):
        data = bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8"))
        state = {"users": {"7": {
            "seen": sorted(bot.episode_ids(data)),
            "renderer_version": "consensus-radar-v2.2",
        }}}
        output = io.StringIO()
        with redirect_stdout(output):
            bot.sync(state, data, lambda: None)
        deliver.assert_not_called()
        self.assertIn("missing Telegram message_id", output.getvalue())
        self.assertIn("Consensus Radar", output.getvalue())
        self.assertEqual(state["users"]["7"]["migration_blocked"], "missing_message_id")
        output = io.StringIO()
        with redirect_stdout(output):
            bot.sync(state, data, lambda: None)
        self.assertNotIn("Manual migration required", output.getvalue())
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
    @patch.object(bot, "deliver", return_value="edited")
    def test_v23_migrates_existing_message_once(self, deliver, _lookup):
        state = {"users": {"7": {
            "seen": sorted(bot.episode_ids(bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8")))),
            "message_id": 99, "renderer_version": "consensus-radar-v2.2",
        }}}
        data = bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8"))
        bot.sync(state, data, lambda: None)
        self.assertEqual(deliver.call_count, 1)
        self.assertTrue(deliver.call_args.kwargs["force_edit"])
        self.assertEqual(state["users"]["7"]["renderer_version"], bot.RENDERER_VERSION)
        bot.sync(state, data, lambda: None)
        self.assertEqual(deliver.call_count, 1)
