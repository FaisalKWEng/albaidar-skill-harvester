"""اختبارات جامع سجل التصفح (history_collect.py). قواعد بيانات اصطناعية في مجلدات مؤقتة فقط."""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402
import history_collect as H  # noqa: E402

SECRET = "zz-secret-marker-7731"


def firefox_db(path: Path, rows):
    """rows: (url, title, [(epoch, visit_type)], hidden)"""
    con = sqlite3.connect(str(path))
    con.executescript(
        "CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url LONGVARCHAR, title LONGVARCHAR, hidden INTEGER DEFAULT 0);"
        "CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, from_visit INTEGER, place_id INTEGER, "
        "visit_date INTEGER, visit_type INTEGER, session INTEGER);")
    for url, title, visits, hidden in rows:
        cur = con.execute("INSERT INTO moz_places (url, title, hidden) VALUES (?,?,?)", (url, title, hidden))
        for epoch, vtype in visits:
            con.execute("INSERT INTO moz_historyvisits (place_id, visit_date, visit_type) VALUES (?,?,?)",
                        (cur.lastrowid, H.epoch_to_firefox(epoch), vtype))
    con.commit()
    con.close()


def chromium_db(path: Path, rows):
    """rows: (url, title, [(epoch, transition, duration_seconds)], hidden)"""
    con = sqlite3.connect(str(path))
    con.executescript(
        "CREATE TABLE urls (id INTEGER PRIMARY KEY, url LONGVARCHAR, title LONGVARCHAR, visit_count INTEGER DEFAULT 0,"
        " typed_count INTEGER DEFAULT 0, last_visit_time INTEGER, hidden INTEGER DEFAULT 0);"
        "CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER, from_visit INTEGER,"
        " transition INTEGER DEFAULT 0, segment_id INTEGER, visit_duration INTEGER DEFAULT 0);")
    for url, title, visits, hidden in rows:
        cur = con.execute("INSERT INTO urls (url, title, hidden) VALUES (?,?,?)", (url, title, hidden))
        for epoch, trans, dur in visits:
            con.execute("INSERT INTO visits (url, visit_time, transition, visit_duration) VALUES (?,?,?,?)",
                        (cur.lastrowid, H.epoch_to_chrome(epoch), trans, int(dur * 1_000_000)))
    con.commit()
    con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="baidar-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        for d in ("intake", "state", "config", "programs", "logs"):
            (self.root / d).mkdir()
        self.prof = Path(tempfile.mkdtemp(prefix="baidar-prof-"))
        self.addCleanup(shutil.rmtree, self.prof, True)
        S.set_root(self.root)
        self.addCleanup(S.set_root, None)
        env = mock.patch.dict(os.environ, {"BAIDAR_ROOT": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.now = time.time()
        self.cfg = H.load_config()

    def config(self, **extra):
        cfg = {"browsers": [], "extra_profiles": [
            {"kind": "firefox", "path": str(self.prof / "ff" / "places.sqlite"), "name": "ff-test"},
            {"kind": "chromium", "path": str(self.prof / "ch" / "History"), "name": "ch-test", "browser": "chrome"}]}
        cfg.update(extra)
        (self.root / "config" / "browsing.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    def dbs(self, ff_rows, ch_rows):
        (self.prof / "ff").mkdir(exist_ok=True)
        (self.prof / "ch").mkdir(exist_ok=True)
        firefox_db(self.prof / "ff" / "places.sqlite", ff_rows)
        chromium_db(self.prof / "ch" / "History", ch_rows)

    def collect(self, **kw):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            res = H.collect(**kw)
        return res, out.getvalue() + err.getvalue()

    def candidates(self):
        path = self.root / "intake" / f"{S.today()}-browsing.jsonl"
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class TestTime(unittest.TestCase):
    def test_epochs(self):
        self.assertEqual(H.chrome_to_epoch(11_644_473_600 * 1_000_000), 0)
        self.assertEqual(H.firefox_to_epoch(1_700_000_000_000_000), 1_700_000_000)
        t = 1_763_000_000.5
        self.assertAlmostEqual(H.chrome_to_epoch(H.epoch_to_chrome(t)), t, places=3)
        self.assertAlmostEqual(H.firefox_to_epoch(H.epoch_to_firefox(t)), t, places=3)


class TestJudge(Base):
    def keep(self, url, title="عنوان طويل بما يكفي"):
        return H.judge(url, title, self.cfg)

    def assertReason(self, url, reason, title="عنوان طويل بما يكفي"):
        ok, why, _ = self.keep(url, title)
        self.assertFalse(ok, url)
        self.assertEqual(why, reason, url)

    def assertKept(self, url, title="عنوان طويل بما يكفي"):
        ok, why, info = self.keep(url, title)
        self.assertTrue(ok, f"{url}: {why}")
        return info

    def test_rules(self):
        # 1 المخطط
        self.assertReason("ftp://example.com/a", "scheme")
        self.assertReason("file:///C:/x.html", "scheme")
        self.assertKept("http://example.com/a")
        # 2 الخاص
        for u in ("http://localhost:3000/x", "http://192.168.1.5/x", "http://[::1]/x", "http://nas.local/x",
                  "http://router.lan/", "http://svc.internal/", "http://site.test/", "http://intranethost/x"):
            self.assertReason(u, "private_host")
        self.assertKept("https://news.example.org/x")
        # 3-4 الممنوع والمسموح
        self.assertReason("https://www.google.com/search?q=x", "denied_domain")
        self.assertReason("https://online.chase.com/x", "denied_domain")
        self.assertReason("https://moe.gov.kw/x", "denied_domain")
        self.assertKept("https://notchase.com/article")
        self.assertKept("https://developers.google.com/maps/docs")
        # المسموح لا يرفع بقية الموانع
        self.assertReason("https://developers.google.com/account/x", "denied_url_part")
        # 5 أجزاء الاسم عدا الأخير
        self.assertReason("https://my.example.com/x", "denied_label")
        self.assertReason("https://login.example.org/x", "denied_label")
        self.assertKept("https://thestar.com.my/news/x")
        # 6 كلمات في الاسم
        self.assertReason("https://mybankworld.com/x", "denied_host_part")
        self.assertKept("https://bnk-news.com/x")
        # 7 المسار
        self.assertReason("https://example.com/user/settings/profile", "denied_url_part")
        self.assertReason("https://example.com/x?next=/checkout", "denied_url_part")
        self.assertKept("https://example.com/blog/post")
        # 8 مفاتيح الاستعلام
        self.assertReason("https://example.com/x?Token=abc", "denied_query_key")
        self.assertKept("https://example.com/x?tok=abc")
        # 9 العنوان
        self.assertReason("https://example.com/x", "no_title", title="قصير")
        self.assertReason("https://example.com/x", "no_title", title=None)
        self.assertReason("https://example.com/x", "denied_title", title="Sign In to continue")
        self.assertReason("https://example.com/x", "denied_title", title="صفحة تسجيل الدخول الآمنة")
        # 10 يوتيوب
        info = self.assertKept("https://www.youtube.com/watch?v=Vid00000001&t=40s", "(3) فيديو جميل جدًا - YouTube")
        self.assertEqual((info["kind"], info["id"], info["format"], info["title"]),
                         ("youtube", "yt-Vid00000001", "video", "فيديو جميل جدًا"))
        info = self.assertKept("https://m.youtube.com/shorts/Short000001", "قصير لكنه طويل - YouTube")
        self.assertEqual(info["format"], "short")
        self.assertReason("https://www.youtube.com/@SomeChannel/videos", "youtube_non_video", "قناة أحدهم - YouTube")
        self.assertReason("https://www.youtube.com/", "youtube_non_video", "YouTube home page")
        self.assertReason("https://music.youtube.com/watch?v=Vid00000001", "denied_domain")
        # 11 مواقع المتصفح
        info = self.assertKept("https://x.com/someone/status/1234567/photo/1", "منشور مهم على إكس")
        self.assertEqual((info["kind"], info["ref"]), ("post", "https://x.com/someone/status/1234567"))
        self.assertReason("https://x.com/home", "social_non_post", "Home / X timeline")
        self.assertReason("https://www.instagram.com/p/abc/", "social_non_post", "منشور على إنستغرام")

    def test_normalization_keeps_allowed_keys(self):
        info = self.assertKept("https://WWW.Example.com/a/?utm_source=x&page=2&ref=tw&id=7&fbclid=f#c")
        self.assertEqual(info["ref"], "https://www.example.com/a?id=7&page=2&ref=tw")
        same = self.assertKept("http://example.com/a?ref=tw&id=7&page=2")
        self.assertEqual(info["id"], same["id"])
        self.assertEqual(info["id"], S.url_id("https://example.com/a?id=7&page=2&ref=tw"))  # كالإضافة اليدوية
        self.assertNotEqual(info["id"], self.assertKept("https://example.com/a?id=7&page=2")["id"])

    def test_long_query(self):
        self.assertReason("https://example.com/a?x=" + "a" * 200, "long_query")
        self.assertKept("https://example.com/a?x=" + "a" * 190)
        self.assertReason("https://example.com/results?q=private+words", "denied_query_key")
        self.assertReason("https://example.com/a?Email=x", "denied_query_key")


class TestCollect(Base):
    def rows(self):
        t = self.now - 3600
        ff = [
            ("https://example.com/kept-ff", "مقالة فايرفوكس جيدة", [(t, 1), (t + 10, 2)], 0),
            ("https://example.com/embed-only", "مقالة مضمّنة فقط هنا", [(t, 4)], 0),
            ("https://example.com/download", "ملف منزّل من الموقع", [(t, 7)], 0),
            ("https://example.com/framed", "رابط داخل إطار هنا", [(t, 8)], 0),
            ("https://example.com/redirect-dest", "وجهة تحويل حقيقية", [(t, 5), (t + 1, 6)], 0),
            ("https://example.com/hidden", "مقالة مخفية هنا جدًا", [(t, 1)], 1),
            ("https://example.com/old", "مقالة قديمة جدًا هنا", [(self.now - 10 * 86400, 1)], 0),
            (f"https://mail.google.com/{SECRET}", f"بريد {SECRET} خاص", [(t, 1)], 0),
            ("https://www.youtube.com/watch?v=Vid00000001", "فيديو من السجل - YouTube", [(t, 1)], 0),
            ("https://www.youtube.com/@chan", "قناة من السجل - YouTube", [(t, 1)], 0),
        ]
        ch = [
            ("https://example.org/kept-ch", "مقالة كروم جيدة جدًا", [(t, 0, 30), (t + 5, 1, 30)], 0),
            ("https://example.org/short", "زيارة قصيرة جدًا هنا", [(t, 0, 2)], 0),
            ("https://example.org/reload", "إعادة تحميل تلقائية", [(t, 3, 30)], 0),
            ("https://example.com/kept-ff", "مقالة فايرفوكس جيدة", [(t + 20, 0, 0)], 0),
            (f"https://example.org/x?token={SECRET}", "صفحة فيها رمز سري", [(t, 0, 30)], 0),
        ]
        return ff, ch

    def test_collect_full(self):
        self.config()
        self.dbs(*self.rows())
        (self.root / "intake" / "old.jsonl").write_text(json.dumps({
            "kind": "youtube", "ref": "https://www.youtube.com/watch?v=Vid00000001", "video_id": "Vid00000001",
            "added": "2026-11-16", "status": "harvested"}) + "\n", encoding="utf-8")
        res, printed = self.collect()
        cands = self.candidates()
        refs = sorted(c["ref"] for c in cands)
        self.assertEqual(refs, ["https://example.com/kept-ff", "https://example.com/redirect-dest",
                                "https://example.org/kept-ch"])
        ff = next(c for c in cands if c["ref"].endswith("kept-ff"))
        self.assertEqual(ff["visits"], 3)  # 2 فايرفوكس + 1 كروم لنفس المعرّف
        self.assertEqual((ff["status"], ff["status_by"], ff["via"], ff["origin"], ff["cat"]),
                         ("candidate", "system", "browsing", "سجل التصفح", None))
        self.assertEqual(cands[0]["ref"], "https://example.com/kept-ff")  # الزيارات أكثر أولًا
        ex = res["excluded"]
        self.assertEqual(ex.get("duplicate"), 2)  # يوتيوب الموجود + تكرار داخل الجولة
        self.assertEqual(ex.get("denied_domain"), 1)
        self.assertEqual(ex.get("youtube_non_video"), 1)
        self.assertEqual(ex.get("short_visit"), 1)
        self.assertEqual(ex.get("denied_query_key"), 1)
        self.assertNotIn("reload", json.dumps(cands))
        self.assertEqual(res["written_file"], f"intake/{S.today()}-browsing.jsonl")
        # الخصوصية: المستبعد لا يظهر في أي ملف ولا في المخرجات
        for p in self.root.rglob("*"):
            if p.is_file():
                self.assertNotIn(SECRET, p.read_text(encoding="utf-8", errors="replace"), p)
        self.assertNotIn(SECRET, printed)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            H.main(["--json"])
            H.main([])
        self.assertNotIn(SECRET, out.getvalue())
        self.assertNotIn(SECRET, json.dumps(res, ensure_ascii=False))
        # تقدّم الحالة: الجولة الثانية لا تجد جديدًا
        state = json.loads((self.root / "state" / "browsing.json").read_text(encoding="utf-8"))
        self.assertIn("firefox:ff-test", state["sources"])
        self.assertNotIn(SECRET, json.dumps(state))
        res2, _ = self.collect()
        self.assertEqual(res2["kept"], 0)
        self.assertEqual(sum(s["found"] for s in res2["sources"]), 0)
        self.assertEqual(len(self.candidates()), 3)
        # --days يتجاوز النافذة ويجد القديم، والموجود يُعدّ مكررًا
        res3, _ = self.collect(days=30, dry_run=True)
        self.assertEqual(res3["kept"], 1)  # example.com/old فقط
        self.assertGreaterEqual(res3["excluded"].get("duplicate", 0), 2)

    def test_dry_run_writes_nothing(self):
        self.config()
        self.dbs(*self.rows())
        before = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        res, _ = self.collect(dry_run=True)
        self.assertEqual(res["kept"], 4)  # المقالات الثلاث والفيديو (لا وارد سابق هنا)
        self.assertIsNone(res["written_file"])
        after = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        self.assertEqual(before, after)

    def test_cap(self):
        self.config(max_candidates_per_run=2)
        t = self.now - 600
        ff = [(f"https://example.com/p{i}", f"مقالة رقم {i} للاختبار", [(t + j, 1) for j in range(i + 1)], 0) for i in range(5)]
        self.dbs(ff, [])
        res, _ = self.collect()
        self.assertEqual(res["kept"], 2)
        self.assertEqual(res["excluded"]["over_cap"], 3)
        self.assertEqual(sorted(c["ref"] for c in self.candidates()), ["https://example.com/p3", "https://example.com/p4"])

    def test_unreadable_profile_warns_and_continues(self):
        self.config()
        (self.prof / "ff").mkdir()
        (self.prof / "ff" / "places.sqlite").write_bytes(b"not a database at all" * 50)
        (self.prof / "ch").mkdir()
        chromium_db(self.prof / "ch" / "History", [("https://example.org/ok", "مقالة كروم صالحة", [(self.now - 60, 0, 20)], 0)])
        res, _ = self.collect()
        self.assertEqual(res["kept"], 1)
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("فايرفوكس", res["warnings"][0])

    def test_wal_is_read(self):
        self.config()
        (self.prof / "ff").mkdir()
        (self.prof / "ch").mkdir()
        chromium_db(self.prof / "ch" / "History", [])
        db = self.prof / "ff" / "places.sqlite"
        firefox_db(db, [])
        con = sqlite3.connect(str(db))
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        cur = con.execute("INSERT INTO moz_places (url, title, hidden) VALUES (?,?,0)",
                          ("https://example.com/in-wal", "مقالة داخل ملف wal"))
        con.execute("INSERT INTO moz_historyvisits (place_id, visit_date, visit_type) VALUES (?,?,1)",
                    (cur.lastrowid, H.epoch_to_firefox(self.now - 60)))
        con.commit()
        try:
            self.assertTrue((self.prof / "ff" / "places.sqlite-wal").exists())
            res, _ = self.collect(dry_run=True)
        finally:
            con.close()
        self.assertEqual(res["kept"], 1)


if __name__ == "__main__":
    unittest.main()
