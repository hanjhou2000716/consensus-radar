from __future__ import annotations
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from scripts import radar_subscribers as bot
from scripts.consensus_notification import render_message

def data(yutinghao_date="2026-12-29", jenny_date="2026-12-24"):
    return {
        "meta": {"updatedAt": "2026-12-29T10:14:41+08:00"},
        "overview": {"asOf": "2026-12-29", "directionScore": 17, "directionLabel": "偏多", "topTargets": []},
        "creators": [
            {"creator": "yutinghao", "latestDate": yutinghao_date, "oneLiner": "游庭皓摘要"},
            {"creator": "jenny", "latestDate": jenny_date, "oneLiner": "財女珍妮摘要"},
        ],
        "episodes": [
            {"creator": "yutinghao", "date": yutinghao_date, "title": "a", "summary": "s", "sourceUrl": "https://example.test/y"},
            {"creator": "jenny", "date": jenny_date, "title": "b", "summary": "s", "sourceUrl": "https://example.test/j"},
        ],
        "cards": [], "sectors": [],
    }

class JennyGateTests(unittest.TestCase):
    def test_jenny_missing_does_not_block(self):
        now = datetime(2026, 12, 29, 10, 30, tzinfo=ZoneInfo("Asia/Taipei"))
        self.assertIsNone(bot.daily_gate(data(), now, "schedule"))
    def test_yutinghao_missing_blocks(self):
        now = datetime(2026, 12, 29, 10, 30, tzinfo=ZoneInfo("Asia/Taipei"))
        self.assertIn("yutinghao", bot.daily_gate(data(yutinghao_date="2026-12-28"), now, "schedule"))
    def test_daily_message_notes_jenny_not_published(self):
        text = render_message({}, data(), daily=True)
        self.assertIn("今日未出集，沿用 12/24", text)
    def test_daily_message_no_note_when_jenny_today(self):
        text = render_message({}, data(jenny_date="2026-12-29"), daily=True)
        self.assertNotIn("今日未出集", text)

if __name__ == "__main__":
    unittest.main()
