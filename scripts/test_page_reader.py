"""اختبارات قارئ الصفحات (page_reader.py). خادم محلي في خيط، ومجلدات مؤقتة فقط."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402
import inbox  # noqa: E402
import page_reader as P  # noqa: E402

PARA = "هذه فقرة عربية طويلة عن صناعة المحتوى والذكاء الاصطناعي، تشرح كيف يُبنى الافتتاح الجيد وكيف يُحفظ انتباه القارئ. "
ARTICLE = f"""<!doctype html><html lang="ar"><head><meta charset="utf-8">
<title>عنوان الوسم</title><meta property="og:title" content="عنوان المقالة">
<meta property="og:site_name" content="موقع التجربة"><meta name="author" content="كاتب">
<meta property="article:published_time" content="2026-11-10T08:00:00Z">
<script>var noise = "SCRIPT_NOISE";</script><style>.x{{color:red}}</style></head>
<body><header>HEADER_NOISE</header><nav><a href="/">NAV_NOISE</a></nav>
<div class="sidebar">SIDEBAR_TEXT قصير</div>
<article><h1>العنوان الرئيسي</h1>
<p>{PARA * 6}</p>
<h4>عنوان فرعي صغير</h4>
<ul><li>البند الأول</li><li>البند <b>الثاني</b></li></ul>
<blockquote>اقتباس مهم</blockquote>
<pre><code>print("مرحبا")
  indented()</code></pre>
<table><tr><th>العمود أ</th><th>العمود ب</th></tr><tr><td>1</td><td>2</td></tr></table>
<img src="x.png" alt="رسم توضيحي">
<p>{PARA * 6}</p>
<form><button>FORM_NOISE</button></form>
</article><footer>FOOTER_NOISE</footer><aside>ASIDE_NOISE</aside></body></html>"""

CP1256_TEXT = "مرحبا بكم في صفحة بترميز ويندوز العربي. " * 20
CP1256 = (f'<html><head><meta http-equiv="Content-Type" content="text/html; charset=windows-1256">'
          f'<title>صفحة قديمة</title></head><body><p>{CP1256_TEXT}</p></body></html>').encode("cp1256")
THIN = "<html><head><title>صفحة قليلة النص</title></head><body><p>سجّل الدخول للمتابعة.</p></body></html>"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body: bytes, ctype: str, code=200, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/article":
            self.send(ARTICLE.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/cp1256":
            self.send(CP1256, "text/html")
        elif path == "/thin":
            self.send(THIN.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/pdf":
            self.send(b"%PDF-1.4 ...", "application/pdf")
        elif path == "/redirect":
            self.send(b"", "text/html", 302, {"Location": "/article"})
        elif path == "/plain":
            self.send(("نص عادي " * 100).encode("utf-8"), "text/plain; charset=utf-8")
        else:
            self.send(b"missing", "text/html", 404)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="baidar-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for d in ("intake", "state", "pages", "programs", "config"):
            (self.root / d).mkdir()
        S.set_root(self.root)
        self.addCleanup(S.set_root, None)
        env = mock.patch.dict(os.environ, {"BAIDAR_ROOT": str(self.root), "BAIDAR_ALLOW_PRIVATE": "1"})
        env.start()
        self.addCleanup(env.stop)

    def add(self, path, **kw):
        with contextlib.redirect_stderr(io.StringIO()):
            return inbox.add_one(self.base + path, **kw)["id"]

    def report(self, iid):
        return (self.root / "pages" / f"{iid}.md").read_text(encoding="utf-8")

    def front(self, text):
        head = text.split("---\n")[1]
        return {line.split(": ", 1)[0]: json.loads(line.split(": ", 1)[1]) for line in head.strip().splitlines()}


class TestReader(Base):
    def test_article(self):
        iid = self.add("/article")
        r = P.read_one(iid)
        self.assertEqual(r["result"], "read", r)
        text = self.report(iid)
        fm = self.front(text)
        self.assertEqual((fm["id"], fm["title"], fm["site"], fm["author"], fm["published"], fm["reader"]),
                         (iid, "عنوان المقالة", "موقع التجربة", "كاتب", "2026-11-10T08:00:00Z", "page_reader/1"))
        self.assertFalse(fm["thin"])
        self.assertFalse(fm["truncated"])
        self.assertEqual(fm["url"], self.base + "/article")
        for key in ("final_url", "fetched_at", "chars"):
            self.assertIn(key, fm)
        body = text.split("---\n", 2)[2]
        self.assertIn("# عنوان المقالة", body)
        self.assertIn("## العنوان الرئيسي", body)
        self.assertIn("### عنوان فرعي صغير", body)
        self.assertIn("- البند الأول", body)
        self.assertIn("- البند الثاني", body)
        self.assertIn("> اقتباس مهم", body)
        self.assertIn('```\nprint("مرحبا")\n  indented()\n```', body)
        self.assertIn("العمود أ | العمود ب", body)
        self.assertIn("1 | 2", body)
        self.assertIn("[صورة: رسم توضيحي]", body)
        for noise in ("SCRIPT_NOISE", "NAV_NOISE", "HEADER_NOISE", "FOOTER_NOISE", "ASIDE_NOISE", "FORM_NOISE",
                      "SIDEBAR_TEXT", "color:red"):
            self.assertNotIn(noise, body)
        it = S.find(iid)
        self.assertEqual(it["report"], f"pages/{iid}.md")
        self.assertEqual(it["title"], "عنوان المقالة")  # كان فارغًا
        self.assertEqual(it["status"], "pending")
        # موجود: يُتخطى، و --force يعيده
        self.assertEqual(P.read_one(iid)["result"], "skipped")
        self.assertEqual(P.read_one(iid, force=True)["result"], "read")

    def test_title_not_overwritten(self):
        iid = self.add("/article", meta={"title": "عنوان صاحب المنظومة"})
        P.read_one(iid)
        self.assertEqual(S.find(iid)["title"], "عنوان صاحب المنظومة")

    def test_cp1256(self):
        iid = self.add("/cp1256")
        self.assertEqual(P.read_one(iid)["result"], "read")
        text = self.report(iid)
        self.assertIn("مرحبا بكم في صفحة بترميز ويندوز العربي.", text)
        self.assertEqual(self.front(text)["title"], "صفحة قديمة")

    def test_thin(self):
        iid = self.add("/thin")
        r = P.read_one(iid)
        self.assertEqual(r["result"], "read")
        text = self.report(iid)
        self.assertTrue(self.front(text)["thin"])
        self.assertIn(P.MSG_THIN, text)

    def test_truncation(self):
        iid = self.add("/article")
        P.read_one(iid, max_chars=500)
        fm = self.front(self.report(iid))
        self.assertTrue(fm["truncated"])
        self.assertLessEqual(fm["chars"], 500)

    def test_pdf_and_404(self):
        iid = self.add("/pdf")
        r = P.read_one(iid)
        self.assertEqual((r["result"], r["reason"]), ("failed", P.MSG_NOT_TEXT))
        self.assertFalse((self.root / "pages" / f"{iid}.md").exists())
        it = S.find(iid)
        self.assertEqual((it["report_tries"], it["report_error"]), (1, P.MSG_NOT_TEXT))
        r = P.read_one(self.add("/nothing"))
        self.assertIn("404", r["reason"])

    def test_redirect_and_plain(self):
        iid = self.add("/redirect")
        self.assertEqual(P.read_one(iid)["result"], "read")
        self.assertEqual(self.front(self.report(iid))["final_url"], self.base + "/article")
        iid = self.add("/plain")
        self.assertEqual(P.read_one(iid)["result"], "read")
        self.assertIn("نص عادي", self.report(iid))

    def test_private_refused_without_env(self):
        iid = self.add("/article")
        with mock.patch.dict(os.environ, {"BAIDAR_ALLOW_PRIVATE": "0"}):
            r = P.read_one(iid)
        self.assertEqual(r["result"], "failed")
        self.assertIn("محلي", r["reason"])
        self.assertFalse((self.root / "pages" / f"{iid}.md").exists())

    def test_eligibility(self):
        cand = self.add("/article", candidate=True)
        self.assertEqual(P.read_one(cand)["result"], "skipped")
        with contextlib.redirect_stderr(io.StringIO()):
            post = inbox.add_one("https://x.com/someone/status/123")["id"]
            yt = inbox.add_one("https://youtu.be/Vid00000001")["id"]
        r = P.read_one(post)
        self.assertEqual((r["result"], r["reason"]), ("skipped", P.MSG_MANUAL))
        self.assertEqual(P.read_one(yt)["result"], "skipped")

    def test_unknown_url_does_not_touch_intake(self):
        before = sorted(p.name for p in (self.root / "intake").iterdir())
        r = P.read_one(self.base + "/article")
        self.assertEqual(r["result"], "read")
        self.assertTrue((self.root / r["path"]).exists())
        self.assertEqual(sorted(p.name for p in (self.root / "intake").iterdir()), before)

    def test_read_next_order_and_dry_run(self):
        a = self.add("/article")
        b = self.add("/cp1256", first=True)
        self.add("/thin")
        with contextlib.redirect_stderr(io.StringIO()):
            inbox.add_one("https://x.com/a/status/1")
        res = P.read_next(1, dry_run=True)
        self.assertEqual([r["id"] for r in res["items"]], [b])
        self.assertEqual(res["dry"], 1)
        self.assertEqual(res["manual"], 1)
        self.assertEqual(list((self.root / "pages").iterdir()), [])
        res = P.read_next(2)
        self.assertEqual([r["id"] for r in res["items"]], [b, a])
        self.assertEqual(res["read"], 2)
        res = P.read_next(5)
        self.assertEqual(res["read"], 1)  # thin فقط بقيت
        self.assertEqual(P.read_next(5)["items"], [])

    def test_next_order_priority_rank_file_line(self):
        a = self.add("/article")
        b = self.add("/cp1256")
        c = self.add("/thin")
        d = self.add("/plain")
        S.update_item(c, {"rank": 2})
        S.update_item(d, {"priority": 1})
        # ملف أقدم اسمًا يأتي قبل ملف اليوم عند التساوي
        older = self.root / "intake" / "2000-01-01-inbox.jsonl"
        older.write_text(json.dumps({"id": "w-older00001", "kind": "web", "ref": self.base + "/redirect",
                                     "added": "2000-01-01", "status": "pending"}) + "\n", encoding="utf-8")
        res = P.read_next(10, dry_run=True)
        self.assertEqual([r["id"] for r in res["items"]], [d, c, "w-older00001", a, b])

    def test_failed_items_stop_after_tries(self):
        iid = self.add("/pdf")
        for _ in range(P.MAX_TRIES):
            self.assertEqual(P.read_next(1)["failed"], 1)
        self.assertEqual(P.read_next(1)["items"], [])
        self.assertEqual(P.read_one(iid)["result"], "failed")  # بالاسم يُحاوَل دائمًا

    def test_cli(self):
        iid = self.add("/article")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = P.main(["--next", "3", "--json"])
        self.assertEqual(code, 0)
        res = json.loads(out.getvalue())
        self.assertEqual((res["read"], res["items"][0]["id"]), (1, iid))


if __name__ == "__main__":
    unittest.main()
