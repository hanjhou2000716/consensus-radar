from __future__ import annotations

import copy
import unittest

from scripts.consensus_notification import changed, content_version, render_keyboard, render_message


class ConsensusNotificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old = {
            "meta": {"priceDate": "2026-12-14", "pricesUpdatedAt": "old"},
            "overview": {"asOf": "2026-12-14", "directionScore": 31, "directionLabel": "偏多", "topTargets": []},
            "creators": [{"creator": "gooaye", "latestDate": "2026-12-12", "oneLiner": "AI <長期>"}],
            "episodes": [{"creator": "gooaye", "date": "2026-12-12", "ep": 722, "title": "EP722", "summary": "summary", "sourceUrl": "https://example.test/ep"}],
            "cards": [{"symbol": "A", "close": 10, "changePct": 1, "closeDate": "2026-12-14", "direction": "bullish"}],
            "sectors": [{"sector": "ETF/指數", "score14": 99}, {"sector": "AI 晶片", "score14": 2}, {"sector": "軟體", "score14": -1}],
        }

    def test_price_fields_do_not_change_content_version(self) -> None:
        next_data = copy.deepcopy(self.old)
        next_data["meta"]["pricesUpdatedAt"] = "new"
        next_data["meta"]["priceDate"] = "2026-12-15"
        next_data["cards"][0].update(close=11, changePct=10, closeDate="2026-12-15")
        self.assertEqual(content_version(self.old), content_version(next_data))
        self.assertFalse(changed(self.old, next_data))

    def test_editorial_change_changes_content_version(self) -> None:
        next_data = copy.deepcopy(self.old)
        next_data["episodes"][0]["summary"] = "changed"
        self.assertTrue(changed(self.old, next_data))

    def test_render_message_uses_delta_and_escapes_html(self) -> None:
        current = copy.deepcopy(self.old)
        current["overview"].update(asOf="2026-12-15", directionScore=23, directionLabel="偏多",
                                   topTargets=[{"symbol":"CRWV","direction":"bearish"}])
        current["creators"] = [
            {"creator":"yutinghao","oneLiner":"需求 <強>"},
            {"creator":"jenny","oneLiner":"現金流 & 風險"},
            {"creator":"gooaye","latestDate":"2026-12-12","oneLiner":"AI <長期>"},
        ]
        current["episodes"].append({"creator":"jenny","date":"2026-12-15","ep":1002,
                                    "title":"new","summary":"new","sourceUrl":"https://example.test/new?a=1&b=2"})
        current["episodes"].append({"creator":"yutinghao","date":"2026-12-15","ep":1003,
                                    "title":"morning","summary":"new","sourceUrl":"https://example.test/yu"})
        current["sectors"] += [{"sector":"AI 伺服器","score14":2.4},{"sector":"電力","score14":-2}]
        message = render_message(self.old, current)
        self.assertIn("+31→+23", message)
        self.assertIn("CRWV 📉", message)
        self.assertNotIn("股癌", message)
        self.assertNotIn("https://example.test/ep", message)
        self.assertIn("需求 &lt;強&gt;", message)
        self.assertIn("現金流 &amp; 風險", message)
        self.assertIn("AI 伺服器", message)
        self.assertIn('a=1&amp;b=2', message)
        self.assertNotIn("ETF/指數 💪", message)

    def test_render_handles_missing_optional_sections(self) -> None:
        message = render_message({}, self.old)
        self.assertIn("無明顯分歧", message)
        self.assertIn("AI 晶片 💪・軟體 📉", message)
        self.assertIn("📚", message)


    def test_keyboard_uses_telegram_mini_app_button(self) -> None:
        button = render_keyboard()["inline_keyboard"][0][0]
        self.assertEqual(button["text"], "🎙️ Consensus Radar")
        self.assertEqual(button["web_app"]["url"], "https://hanjhou2000716.github.io/consensus-radar/")
        self.assertNotIn("url", button)

    def test_latest_creator_conflict_is_rendered_with_directions(self) -> None:
        current = copy.deepcopy(self.old)
        current["overview"]["topTargets"] = [{"symbol": "NVDA", "direction": "divergent"}]
        current["cards"] = [{"symbol": "NVDA", "creatorViews": [
            {"creator": "gooaye", "date": "2026-12-16", "stance": "mention"},
            {"creator": "yutinghao", "date": "2026-12-16", "stance": "bearish"},
            {"creator": "jenny", "date": "2026-12-16", "stance": "bullish"},
        ]}]
        text = render_message({}, current)
        self.assertIn("NVDA ⚖️", text)
        self.assertIn("NVDA｜", text)
        self.assertIn("游庭皓", text)
        self.assertIn("財女珍妮", text)

    def test_sectors_without_one_polarity_do_not_claim_false_downtrend(self) -> None:
        positive = copy.deepcopy(self.old)
        positive["sectors"] = [{"sector": "AI 晶片", "score14": 2}]
        self.assertIn("AI 晶片 💪・尚無負向族群 📉", render_message({}, positive))
        negative = copy.deepcopy(self.old)
        negative["sectors"] = [{"sector": "軟體", "score14": -2}]
        self.assertIn("尚無正向族群 💪・軟體 📉", render_message({}, negative))

    def test_stance_change_is_reported(self) -> None:
        previous = copy.deepcopy(self.old)
        current = copy.deepcopy(self.old)
        previous["cards"][0]["creatorViews"] = [
            {"creator": "gooaye", "date": "2026-12-14", "stance": "neutral"}
        ]
        current["cards"][0]["creatorViews"] = [
            {"creator": "gooaye", "date": "2026-12-16", "stance": "bullish"}
        ]
        message = render_message(previous, current, selected_episodes=set())
        self.assertIn("觀點 A 🐳 股癌 中立→偏多", message)

    def test_single_episode_board_does_not_name_other_creators(self):
        data = {
            "episodes": [{"creator": "gooaye", "ep": 724, "date": "2026-12-19",
                          "sourceUrl": "https://gooaye-notes.com/ep/724?tab=tx"}],
            "creators": [{"creator": "gooaye", "name": "股癌", "telegramBrief": "資安平台"}],
            "cards": [{"symbol": "AMZN", "direction": "bullish", "sameDirectionCount": 2,
                       "creatorViews": [{"creator": key, "stance": "bullish"}
                                        for key in ("yutinghao", "jenny")]}],
        }
        text = render_message({}, data, {"gooaye:724:2026-12-19"})
        self.assertIn("2 人同向看多", text)
        self.assertIn("資安平台", text)
        self.assertNotIn("游庭皓", text)
        self.assertNotIn("財女珍妮", text)
        self.assertEqual(text.count("<a href="), 1)


if __name__ == "__main__":
    unittest.main()
