import unittest
from unittest.mock import patch
from scripts import radar_subscribers as bot


def update(i, cmd, kind="private"):
    return dict(update_id=i, message=dict(chat=dict(id=7, type=kind), text=cmd, **{"from": dict(id=7)}))


class TestSubscriptions(unittest.TestCase):
    def test_privacy_and_replay(self):
        s = dict(users={}, offset=0, answers={})
        bot.process(s, [update(1, "/start", "group")])
        self.assertFalse(s["users"])
        bot.process(s, [update(2, "/start"), update(3, "/status")])
        self.assertTrue(s["answers"]["7"])
        bot.process(s, [update(4, "/stop"), update(2, "/start")])
        self.assertFalse(s["users"])
        self.assertFalse(s["answers"]["7"])

    @patch.object(bot, "api")
    def test_receipts(self, api):
        user = dict(message_id=2)
        api.side_effect = [{"error_code":400,"description":"message to edit not found"},
                           {"ok":True,"result":{"message_id":3,"chat":{"id":7}}}, {}, {"error_code":403}]
        self.assertEqual(bot.deliver("7", user, "hello"), "confirmed")
        self.assertEqual(user["message_id"], 3)
        self.assertEqual(bot.deliver("7", user, "hello"), "unknown")
        self.assertEqual(bot.deliver("7", user, "hello"), "blocked")
        self.assertEqual([c.args[0] for c in api.call_args_list],
                         ["editMessageText","sendMessage","editMessageText","editMessageText"])

    @patch.object(bot, "api", return_value={"ok":True, "result":[]})
    @patch.object(bot, "deliver", side_effect=["blocked","confirmed"])
    def test_isolated_and_deduplicated(self, deliver, api):
        s = dict(offset=0, answers={}, users={"7":{"seen":[]}, "8":{"seen":[]}})
        data = bot.json.loads(bot.Path("data.json").read_text(encoding="utf-8"))
        for _ in range(2):
            bot.sync(s, data, lambda: None)
        self.assertEqual(deliver.call_count, 2)
        self.assertEqual(list(s["users"]), ["8"])
