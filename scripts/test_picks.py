"""اختبارات صندوق «مختارات تويتر»: الإضافة والتصنيف والتصفية، وقراءة رابط التغريدة، وصورة المختارة في الخادم."""

import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402
import inbox  # noqa: E402
import page_reader as PR  # noqa: E402

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64).decode("ascii")


def make_root(with_nasher=True) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="baidar-picks-"))
    for d in ("intake", "programs", "state", "logs", "pages", "eye", "config"):
        (tmp / d).mkdir()
    progs = [("clips", "استوديو المقاطع")] + ([("poster", "الناشر")] if with_nasher else [])
    for pid, name in progs:
        (tmp / "programs" / f"{pid}.json").write_text(json.dumps({"id": pid, "name": name}, ensure_ascii=False),
                                                      encoding="utf-8")
    return tmp


class Base(unittest.TestCase):
    poster = True

    def setUp(self):
        self.root = make_root(self.poster)
        self.addCleanup(shutil.rmtree, self.root, True)
        S.set_root(self.root)
        self.addCleanup(S.set_root, None)


class TestXStatusUrl(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(S.x_status_url("https://x.com/abc/status/1234567890?s=20"), "https://x.com/abc/status/1234567890")
        self.assertEqual(S.x_status_url("https://twitter.com/a_b/status/99999999/photo/1"), "https://x.com/a_b/status/99999999")
        self.assertEqual(S.x_status_url("https://mobile.twitter.com/a/statuses/123456"), "https://x.com/a/status/123456")
        self.assertEqual(S.x_status_url("https://x.com/i/web/status/123456"), "https://x.com/i/web/status/123456")
        for bad in ("https://x.com/abc", "https://example.com/a/status/123456", "", None, "x.com/a/status/1"):
            self.assertIsNone(S.x_status_url(bad))


class TestInboxPicks(Base):
    def test_add_defaults_and_list(self):
        r = inbox.add_one("نص تغريدة أعجبتني", as_text=True, pick="x", via="hub")
        self.assertTrue(r["created"])
        it = S.find(r["id"])
        self.assertEqual(it["pick"], "x")
        self.assertEqual(it["hints"], ["poster"])
        self.assertEqual(it["cat"], "craft")
        self.assertNotIn("pick_type", it)
        inbox.add_one("مادة عادية", as_text=True)
        total, items = inbox.list_items(pick="x")
        self.assertEqual(total, 1)
        self.assertEqual(items[0]["pick_label"], "مختارات تويتر")
        total, _ = inbox.list_items(pick="none")
        self.assertEqual(total, 1)

    def test_explicit_to_and_cat_win(self):
        r = inbox.add_one("رد ذكي", as_text=True, pick="x", to="clips", cat="lang")
        it = S.find(r["id"])
        self.assertEqual(it["hints"], ["clips"])
        self.assertEqual(it["cat"], "lang")

    def test_set_pick_type_and_filter(self):
        a = inbox.add_one("تغريدة", as_text=True, pick="x")["id"]
        b = inbox.add_one("رد", as_text=True, pick="x")["id"]
        inbox.set_items([a], pick_type="tweet", by="baidar")
        inbox.set_items([b], pick_type="reply", by="owner")
        self.assertEqual(inbox.list_items(pick="x", pick_type="tweet")[1][0]["id"], a)
        self.assertEqual(inbox.list_items(pick="x", pick_type="reply")[1][0]["pick_type_label"], "رد")
        self.assertEqual(inbox.list_items(pick="x", pick_type="none")[0], 0)
        inbox.set_items([b], pick_type="none")
        self.assertNotIn("pick_type", {k: v for k, v in S.find(b).items() if v is not None})
        self.assertEqual(inbox.list_items(pick="x", pick_type="none")[0], 1)
        st = inbox.stats()["picks"]["x"]
        self.assertEqual(st, {"tweet": 1, "reply": 0, "none": 1})

    def test_bad_values(self):
        with self.assertRaises(inbox.StoreError):
            inbox.add_one("نص", as_text=True, pick="y")
        a = inbox.add_one("نص", as_text=True, pick="x")["id"]
        with self.assertRaises(inbox.StoreError):
            inbox.set_items([a], pick_type="thread")

    def test_existing_item_joins_box_without_losing_fields(self):
        r = inbox.add_one("فكرة", as_text=True, cat="ai", to="clips")
        inbox.add_one("فكرة", as_text=True, pick="x")
        it = S.find(r["id"])
        self.assertEqual(it["pick"], "x")
        self.assertEqual(it["cat"], "ai")
        self.assertEqual(it["hints"], ["clips"])

    def test_api_add_file_and_list(self):
        resp, code = inbox.run_api(json.dumps({"op": "add_file", "name": "لقطة.png", "content_base64": PNG,
                                               "pick": "x", "via": "hub"}).encode("utf-8"))
        self.assertTrue(resp["ok"], resp)
        iid = resp["results"][0]["id"]
        self.assertEqual(S.find(iid)["kind"], "image")
        resp, _ = inbox.run_api(json.dumps({"op": "list", "pick": "x", "pick_type": ["none"]}).encode("utf-8"))
        self.assertEqual(resp["total"], 1)
        resp, _ = inbox.run_api(json.dumps({"op": "set", "ids": [iid], "pick_type": "reply"}).encode("utf-8"))
        self.assertTrue(resp["ok"], resp)
        self.assertEqual(resp["items"][0]["pick_type"], "reply")
        meta, _ = inbox.run_api(b'{"op":"meta"}')
        self.assertEqual(meta["picks"][0]["id"], "x")


class TestNoNasher(Base):
    poster = False

    def test_default_branch_skipped_if_unknown(self):
        r = inbox.add_one("تغريدة", as_text=True, pick="x")
        self.assertNotIn("hints", S.find(r["id"]))


class FakeResp:
    def __init__(self, data: bytes):
        self.data = data

    def read(self, n=-1):
        return self.data if n < 0 else self.data[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self, data: bytes, seen: list):
        self.data, self.seen = data, seen

    def open(self, req, timeout=None):
        self.seen.append(req.full_url)
        return FakeResp(self.data)


class TestTweetReader(Base):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"BAIDAR_ALLOW_PRIVATE": "1"})
        env.start()
        self.addCleanup(env.stop)

    def oembed(self, obj):
        seen = []
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        return mock.patch.object(PR.urllib.request, "build_opener", lambda *a: FakeOpener(data, seen)), seen

    def test_eligible_and_read(self):
        r = inbox.add_one("https://x.com/someone/status/1234567890?s=20", pick="x")
        it = S.find(r["id"])
        self.assertEqual(it["kind"], "post")
        self.assertIsNone(PR.eligible(it))
        other = inbox.add_one("https://x.com/someone")
        self.assertEqual(PR.eligible(S.find(other["id"])), PR.MSG_MANUAL)
        patch, seen = self.oembed({"author_name": "فلان", "html": '<blockquote class="twitter-tweet"><p lang="ar">'
                                   'جملة قصيرة <a href="https://t.co/x">رابط</a></p>&mdash; فلان (@someone) '
                                   '<a href="https://x.com/someone/status/1234567890">26 نوفمبر 2026</a></blockquote>'})
        with patch:
            res = PR.read_one(r["id"])
        self.assertEqual(res["result"], "read", res)
        self.assertFalse(res["thin"])
        self.assertIn("publish.twitter.com/oembed", seen[0])
        self.assertIn("1234567890", seen[0])
        text = (self.root / res["path"]).read_text(encoding="utf-8")
        self.assertIn("جملة قصيرة", text)
        self.assertEqual(S.find(r["id"])["report"], res["path"])
        picked, manual = PR.next_items(5)
        self.assertEqual(manual, 1)

    def test_bad_oembed(self):
        r = inbox.add_one("https://x.com/someone/status/1234567891", pick="x")
        patch, _ = self.oembed({"error": "x"})
        with patch:
            res = PR.read_one(r["id"])
        self.assertEqual(res["result"], "failed")
        self.assertEqual(S.find(r["id"]).get("report_tries"), 1)


class TestServerPickImage(Base):
    def test_serves_only_picked_images(self):
        import http.client
        import threading
        import server
        shutil.copytree(Path(__file__).resolve().parent.parent / "ui", self.root / "ui")
        with mock.patch.dict(os.environ, {"BAIDAR_ROOT": str(self.root)}):
            httpd = server.make_server(0, server.server_config(), manager_enabled=False, token="t")
            threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
            try:
                port = httpd.app.port
                data = base64.b64decode(PNG)
                picked = inbox.add_one(None, data=data, name="a.png", pick="x")["id"]
                plain = inbox.add_one(None, data=data + b"1", name="b.png")["id"]

                def get(path):
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    c.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
                    r = c.getresponse()
                    body = r.read()
                    c.close()
                    return r, body

                r, body = get(f"/pick-image?id={picked}")
                self.assertEqual(r.status, 200)
                self.assertEqual(r.getheader("Content-Type"), "image/png")
                self.assertEqual(body, data)
                self.assertEqual(get(f"/pick-image?id={plain}")[0].status, 404)
                self.assertEqual(get("/pick-image?id=nothing")[0].status, 404)
                self.assertEqual(get("/pick-image")[0].status, 400)
                r, body = get("/")
                self.assertIn("مختارات تويتر".encode("utf-8"), body)
            finally:
                httpd.shutdown()
                httpd.server_close()


if __name__ == "__main__":
    unittest.main()
