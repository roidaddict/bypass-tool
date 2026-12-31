import base64
import json
import unittest
from urllib.parse import quote

from engine import detect_service
from engine.lootlabs import (
    decode_cc,
    decrypt_data,
    get_cdn_tid,
    get_p_vars,
    get_parameters,
    make_botd,
    solve_webgl_nonce,
    transform_uuid,
)
from engine.router import route_with_service
from engine.util import b64d, guess_destination, normalize_url, wildcard_search
from engine.workink import _b62


class UtilTests(unittest.TestCase):
    def test_normalize_url(self):
        self.assertEqual(normalize_url("loot-link.com/s?abc"), "https://loot-link.com/s?abc")
        self.assertEqual(normalize_url("https://x.test/a"), "https://x.test/a")
        self.assertEqual(normalize_url("  http://x.test  "), "http://x.test")

    def test_wildcard(self):
        self.assertEqual(wildcard_search("p['TID'] = 123;", "p['TID'] = *"), "123;")
        self.assertIsNone(wildcard_search("nothing", "p['TID'] = *"))

    def test_b64d(self):
        enc = base64.b64encode(b"https://example.com/file").decode()
        self.assertEqual(b64d(enc), "https://example.com/file")
        self.assertEqual(b64d(enc.rstrip("=")), "https://example.com/file")

    def test_guess_destination_js_redirect(self):
        html = "<script>window.location.href = 'https://target.example/download/abc';</script>"
        self.assertEqual(guess_destination(html, "https://gate.example/x"),
                         "https://target.example/download/abc")

    def test_guess_destination_meta_refresh(self):
        html = '<meta http-equiv="refresh" content="3;url=https://target.example/go">'
        self.assertEqual(guess_destination(html, "https://gate.example/x"), "https://target.example/go")

    def test_guess_destination_skips_assets(self):
        html = ('<script src="https://cdn.other.example/app.js"></script>'
                '<a href="https://target.example/page">go</a>')
        self.assertEqual(guess_destination(html, "https://gate.example/x"), "https://target.example/page")

    def test_guess_destination_host_self_ignored(self):
        html = '<a href="https://gate.example/other">local</a>'
        self.assertIsNone(guess_destination(html, "https://gate.example/x"))


class LootLabsTests(unittest.TestCase):
    def test_transform_uuid_deterministic(self):
        u = "D1bac1Aa-1D7b-4974-9656-d78F6cf49e5a"
        self.assertEqual(transform_uuid(u), transform_uuid(u))
        self.assertNotEqual(transform_uuid(u), base64.b64encode(u.encode()).decode())

    def test_botd_is_valid_encrypted_payload(self):
        u = "D1bac1Aa-1D7b-4974-9656-d78F6cf49e5a"
        raw = make_botd(u)
        d = json.loads(raw)
        self.assertFalse(d["bot"])
        self.assertIn("encrypted", d)
        self.assertIsInstance(d["webGLSolution"]["nonce"], int)

    def test_nonce_in_range(self):
        n = solve_webgl_nonce("D1bac1Aa-1D7b-4974-9656-d78F6cf49e5a")
        self.assertTrue(0 <= n <= 99999)

    def test_decrypt_data_roundtrip(self):
        key = bytes([7, 200, 13, 99, 42])
        plain = b"https://destination.example/xyz"
        blob = bytes(b ^ key[i % 5] for i, b in enumerate(plain))
        enc = base64.b64encode(key + blob).decode()
        self.assertEqual(decrypt_data(enc), plain.decode())

    def test_decode_cc_single_and_double(self):
        payload = {"title": "x", "link": "https://files.example/a.bin"}
        once = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
        self.assertEqual(decode_cc(once)["link"], payload["link"])
        twice = base64.urlsafe_b64encode(once.encode()).decode()
        self.assertEqual(decode_cc(twice)["link"], payload["link"])
        self.assertEqual(decode_cc(quote(once))["link"], payload["link"])

    def test_cdn_tid_key_parse(self):
        html = ("p['CDN_DOMAIN'] = 'd123.cloudfront.net';\n"
                "p['TID'] = 1015561;\n"
                "p[\"KEY\"] = \"745315432109393170\";\n")
        self.assertEqual(get_cdn_tid(html), ("d123.cloudfront.net", "1015561", "745315432109393170"))

    def test_p_vars(self):
        html = ("p['OFFER'] = '0';\np['WIDGET_VERSION'] = 'v1';\n"
                "p['SHOW_UNLOCKER'] = true;\np['TEST_UNLOCKER_APP'] = -1;")
        pv = get_p_vars(html)
        self.assertEqual(pv["OFFER"], "0")
        self.assertEqual(pv["WIDGET_VERSION"], "v1")
        self.assertEqual(pv["SHOW_UNLOCKER"], "true")
        self.assertEqual(pv["TEST_UNLOCKER_APP"], "-1")


class WorkInkTests(unittest.TestCase):
    def test_base62(self):
        self.assertEqual(_b62("a"), 10)
        self.assertEqual(_b62("ba"), 62 * 11 + 10)
        self.assertEqual(_b62("10"), 62)

    @staticmethod
    def _enc_hex(text, key, ce0=7):
        kb = [ord(c) & 255 for c in key]
        data = bytearray([ce0])
        ce = ce0
        for i, ch in enumerate(text.encode()):
            k = kb[(i * 2 + ce) % len(kb)]
            data.append((((ch ^ k) + (i % 8)) & 255))
            ce = (ce * 19 + 29) % 256
        return data.hex()

    def test_decode_frame_roundtrip(self):
        from engine.workink import _INNER_KEY, _OUTER_KEY, decode_frame
        inner = json.dumps({"url": "https://dest.example/file"})
        outer = json.dumps({"type": "s_lkds", "payload": self._enc_hex(inner, _INNER_KEY)})
        t, payload = decode_frame(self._enc_hex(outer, _OUTER_KEY))
        self.assertEqual(t, "s_lkds")
        self.assertEqual(payload["url"], "https://dest.example/file")

    def test_decode_frame_garbage(self):
        from engine.workink import decode_frame
        self.assertEqual(decode_frame("zz"), (None, None))
        self.assertEqual(decode_frame(b"\x00\x01"), (None, None))

    def test_offer_gate_info(self):
        from engine.workink import _fmt_offer_gate, _offer_gate_info
        info = _offer_gate_info({"135": {
            "title": "Timezones", "checkpoints": ["Download the app", "Install the app", "Open the app"],
            "publicTemplateData": {"advertiserName": "TeraShift GmbH", "appName": "Timezones"},
        }})
        self.assertTrue(info["install_like"])
        msg = _fmt_offer_gate(info)
        self.assertIn("offer 135", msg)
        self.assertIn("TeraShift GmbH", msg)


class RouterTests(unittest.TestCase):
    def test_detect(self):
        self.assertEqual(detect_service("https://loot-link.com/s?abc"), "lootlabs")
        self.assertEqual(detect_service("https://links.lootlabs.gg/s?abc"), "lootlabs")
        self.assertEqual(detect_service("https://work.ink/abc/def"), "work.ink")
        self.assertEqual(detect_service("https://linkvertise.com/123/abc"), "linkvertise")
        self.assertEqual(detect_service("https://rekonise.com/abc"), "rekonise.com")
        self.assertEqual(detect_service("https://bit.ly/abc"), "shortener")
        self.assertEqual(detect_service("https://example.com/x"), "generic")

    def test_dead_host_raises(self):
        with self.assertRaises(RuntimeError):
            route_with_service("https://mendationforc.info/x")


if __name__ == "__main__":
    unittest.main()
