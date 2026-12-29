"""Run with python -m unittest discover -s tests -v (no HA required)."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest

path = Path(__file__).resolve().parents[1] / "custom_components/meshchile_notify/protocol.py"
spec = importlib.util.spec_from_file_location("meshchan_protocol", path)
protocol = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = protocol
spec.loader.exec_module(protocol)

BASE = dict(host="example.invalid", port=8884, username="fixture", password="fixture",
            prefix="meshchan/CL", channels="Public,bots,alerts",
            sender="HOME-ASSISTANT", origin_island="ABC", origin_bridge="a"*64,
            max_bytes=120)


class TestProtocol(unittest.TestCase):
    def test_envelope_matches_observed_contract(self):
        topic, payload = protocol.make_message(BASE, "bots", "Prueba", now=1798560819,
                                               message_id="0123456789abcdef")
        self.assertEqual(topic, "meshchan/CL/bots")
        self.assertEqual(json.loads(payload), {
            "v": 1, "id": "0123456789abcdef", "channel": "bots", "text": "Prueba",
            "sender": "HOME-ASSISTANT", "sender_id": "HOME-ASSISTANT",
            "origin_bridge": "a"*64, "origin_island": "ABC", "ts": 1798560819,
        })

    def test_unique_message_ids_bridge_stable(self):
        a = json.loads(protocol.make_message(BASE, "bots", "A")[1])
        b = json.loads(protocol.make_message(BASE, "bots", "B")[1])
        self.assertNotEqual(a["id"], b["id"])
        self.assertRegex(a["id"], r"^[0-9a-f]{16}$")
        self.assertEqual(a["origin_bridge"], b["origin_bridge"])

    def test_title_and_unicode_byte_count(self):
        config = {**BASE, "max_bytes": 8}
        msg = json.loads(protocol.make_message(config, "bots", "á", "OK")[1])
        self.assertEqual(msg["text"], "OK: á")
        with self.assertRaises(protocol.ProtocolError):
            protocol.make_message(config, "bots", "ááááá")
        with self.assertRaises(protocol.ProtocolError):
            protocol.make_message(config, "bots", "😀😀", "A")

    def test_invalid_channel_or_blank_message(self):
        for ch in ["public", "unknown", "+", "bots/#"]:
            with self.assertRaises(protocol.ProtocolError):
                protocol.make_message(BASE, ch, "hola")
        for msg in ["", "\n", "a\x00b"]:
            with self.assertRaises(protocol.ProtocolError):
                protocol.make_message(BASE, "bots", msg)

    def test_config_validation(self):
        config = protocol.validate_config({**BASE, "origin_island":" abc ",
                                          "channels":"Public, bots", "prefix":"meshchan/CL/"})
        self.assertEqual(config["origin_island"], "ABC")
        self.assertEqual(config["channels"], "Public,bots")
        self.assertEqual(config["prefix"], "meshchan/CL")
        for k,v in [("channels","bots,BOTS"),("prefix","meshchan/#"),("max_bytes",143),
                    ("sender","x\ny"),("origin_island","CA"),("host","https://example.org")]:
            with self.assertRaises(protocol.ProtocolError):
                protocol.validate_config({**BASE, k:v})

    def test_rate_limit_interval(self):
        rate = protocol.RateLimiter()
        self.assertEqual(rate.delay(0), 0)
        rate.record(0)
        self.assertEqual(rate.delay(1), 2)
        self.assertEqual(rate.delay(3), 0)

    def test_rate_limit_rolling_minute(self):
        rate = protocol.RateLimiter()
        for n in range(10):
            rate.record(n*3)
        self.assertEqual(rate.delay(30), 30)
        self.assertEqual(rate.delay(60), 0)


if __name__ == "__main__":
    unittest.main()
