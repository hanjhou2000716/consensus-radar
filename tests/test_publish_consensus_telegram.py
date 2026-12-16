from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.publish_consensus_telegram import prepare, send
from scripts.consensus_notification import render_keyboard


def payload():
    return {
        "overview": {"asOf":"2026-12-15","directionScore":23,"directionLabel":"偏多",
                     "topTargets":[{"symbol":"CRWV","direction":"bearish"}]},
        "creators":[{"creator":"gooaye","name":"股癌","latestDate":"2026-12-12","oneLiner":"AI長期"},
                    {"creator":"yutinghao","name":"游庭皓","latestDate":"2026-12-15","oneLiner":"保持謹慎"},
                    {"creator":"jenny","name":"財女珍妮","latestDate":"2026-12-15","oneLiner":"現金流"}],
        "episodes":[{"creator":"gooaye","date":"2026-12-12","ep":722,"title":"722","summary":"x","sourceUrl":"https://example.test/722"}],
        "cards":[{"symbol":"CRWV","name":"CoreWeave","sector":"AI","direction":"bearish","consensus14":-1,
                  "score100":-50,"creatorViews":[],"history":[]}],
        "sectors":[{"sector":"AI","score14":2}]
    }


class ConsensusTelegramDeliveryTests(unittest.TestCase):
    def test_prepare_blocks_without_credentials_and_writes_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); prev=root/"prev.json"; curr=root/"curr.json"
            ledger=root/"ledger.json"; notice=root/"notice.html"
            prev.write_text(json.dumps({}),encoding="utf-8")
            curr.write_text(json.dumps(payload()),encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True), patch("scripts.publish_consensus_telegram._verify_pages", return_value=True):
                status=prepare(prev,curr,ledger,notice,"abc123",wait_seconds=0)
            self.assertEqual(status,"BLOCKED")
            self.assertTrue(notice.exists())
            self.assertFalse(ledger.exists())

    def test_missing_previous_message_keeps_draft_without_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prev, curr = root / "prev.json", root / "curr.json"
            ledger, notice = root / "ledger.json", root / "notice.html"
            prev.write_text("{}", encoding="utf-8")
            curr.write_text(json.dumps(payload()), encoding="utf-8")
            original = '{"schema": 1, "deliveries": {}}'
            ledger.write_text(original, encoding="utf-8")
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "CONSENSUS_RADAR_TELEGRAM_CHAT_ID": "chat"}), \
                 patch("scripts.publish_consensus_telegram._verify_pages", return_value=True), \
                 patch("scripts.publish_consensus_telegram.urllib.request.urlopen") as api:
                self.assertEqual(prepare(prev, curr, ledger, notice, "abc123"), "SKIP")
                api.assert_not_called()
            self.assertTrue(notice.read_text(encoding="utf-8").strip())
            self.assertEqual(ledger.read_text(encoding="utf-8"), original)

    def test_send_requires_confirmation_and_persists_message_id(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); ledger=root/"ledger.json"; notice=root/"notice.html"
            notice.write_text("<b>test</b>",encoding="utf-8")
            ledger.write_text(json.dumps({"schema":1,"deliveries":{"hash:version":{
                "status":"SENDING","content_version":"version","destination_hash":"hash","attempts":1
            }}}),encoding="utf-8")
            response=type("Response",(),{"__enter__":lambda self:self,"__exit__":lambda *args:None,
                                         "read":lambda self:b'{"ok":true,"result":{"message_id":123}}'})()
            with patch.dict(os.environ,{"TELEGRAM_BOT_TOKEN":"token","CONSENSUS_RADAR_TELEGRAM_CHAT_ID":"chat"},clear=True), \
                 patch("scripts.publish_consensus_telegram.urllib.request.urlopen",return_value=response) as api:
                # Prepare the matching key with the real privacy hash.
                import hashlib
                key=hashlib.sha256(b"chat").hexdigest()[:16]+":version"
                data=json.loads(ledger.read_text())
                entry=data["deliveries"].pop("hash:version")
                entry["destination_hash"]=hashlib.sha256(b"chat").hexdigest()[:16]
                data["deliveries"][key]=entry
                ledger.write_text(json.dumps(data))
                self.assertEqual(send(ledger,notice),"SENT")
                sent_payload = json.loads(api.call_args[0][0].data.decode("utf-8"))
                self.assertEqual(sent_payload["reply_markup"], render_keyboard())
            saved=json.loads(ledger.read_text())
            self.assertEqual(saved["deliveries"][key]["message_id"],123)
            self.assertEqual(saved["deliveries"][key]["status"],"SENT")


if __name__ == "__main__":
    unittest.main()
