"""اختبارات باب البيدر (inbox.py) والمخزن المشترك (baidar_store.py). تعمل على مجلدات مؤقتة فقط."""

import base64
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402
import inbox  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent

LEGACY = [
    {"kind": "youtube", "ref": "https://www.youtube.com/watch?v=Vid00000001", "video_id": "Vid00000001",
     "format": "video", "duration": "17:45", "title": "قديم أول", "channel": "قناة", "watched": "2026-11-16",
     "cat": "ai", "origin": "سجل يوتيوب", "added": "2026-11-16", "status": "pending"},
    {"kind": "youtube", "ref": "https://www.youtube.com/watch?v=Vid00000002", "video_id": "Vid00000002",
     "format": "video", "duration": "14:17", "title": "قديم ثانٍ", "cat": "ai", "added": "2026-11-16",
     "status": "harvested", "harvested_at": "2026-11-16"},
    {"kind": "youtube", "ref": "https://www.youtube.com/watch?v=AAAAAAAAAAA", "video_id": "AAAAAAAAAAA",
     "title": "قديم ثالث", "added": "2026-11-15", "status": "pending"},
]


def make_root() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="baidar-test-"))
    for d in ("intake", "programs", "state", "logs", "pages", "eye", "config"):
        (tmp / d).mkdir()
    for pid, name in (("clips", "استوديو المقاطع"), ("poster", "الناشر"), ("claude-project", "مشروع")):
        (tmp / "programs" / f"{pid}.json").write_text(json.dumps({"id": pid, "name": name}, ensure_ascii=False),
                                                      encoding="utf-8")
    text = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in LEGACY)
    (tmp / "intake" / "2026-11-16-youtube-history.jsonl").write_bytes(text.encode("utf-8"))
    return tmp


TEMP_DIR = Path(tempfile.gettempdir()).resolve()


def outside_temp(path) -> str:
    """الجزء من المسار بعد مجلد الملفات المؤقتة. على ويندوز يقع المؤقت تحت AppData، والبيدر يرفض كل ما تحت AppData،
    فيُفحص في الاختبارات ما بعد المؤقت وحده: ما صنعه الاختبار نفسه."""
    try:
        return str(Path(str(path)).resolve().relative_to(TEMP_DIR))
    except (ValueError, OSError, RuntimeError):
        return str(path)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = make_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        S.set_root(self.root)
        self.addCleanup(S.set_root, None)
        real = S.sensitive_path
        guard = mock.patch.object(S, "sensitive_path", lambda path: real(outside_temp(path)))
        guard.start()
        self.addCleanup(guard.stop)
        env = mock.patch.dict(os.environ, {"BAIDAR_ROOT": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.src = Path(tempfile.mkdtemp(prefix="baidar-src-"))
        self.addCleanup(shutil.rmtree, self.src, True)

    def api(self, req):
        data = req if isinstance(req, bytes) else json.dumps(req, ensure_ascii=False).encode("utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            resp, code = inbox.run_api(data)
        json.dumps(resp, ensure_ascii=False)  # قابل للترميز
        return resp, code

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = inbox.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def lines(self, name):
        return [json.loads(x) for x in (self.root / "intake" / name).read_text(encoding="utf-8").splitlines() if x.strip()]

    def inbox_file(self):
        return f"{S.today()}-inbox.jsonl"


class TestClassify(Base):
    def test_kinds(self):
        c = S.classify("https://www.youtube.com/watch?v=Vid00000001&t=10")
        self.assertEqual((c["kind"], c["video_id"], c["format"]), ("youtube", "Vid00000001", "video"))
        c = S.classify("https://youtube.com/shorts/Short000001?si=abc")
        self.assertEqual((c["kind"], c["format"]), ("youtube", "short"))
        self.assertEqual(c["ref"], "https://www.youtube.com/shorts/Short000001")
        self.assertEqual(S.classify("https://youtu.be/Vid00000001")["video_id"], "Vid00000001")
        # معرّف مجرّد: نص إلا إن طُلب صراحة
        self.assertEqual(S.classify("Vid00000001")["kind"], "text")
        self.assertEqual(S.classify("Vid00000001", as_youtube=True)["video_id"], "Vid00000001")
        self.assertEqual(S.classify("https://youtu.be/Vid00000001", as_youtube=True)["kind"], "youtube")
        with self.assertRaises(S.StoreError):
            S.classify("not a video", as_youtube=True)
        c = S.classify("https://twitter.com/someone/status/12345?s=20")
        self.assertEqual((c["kind"], c["ref"]), ("post", "https://x.com/someone/status/12345"))
        self.assertEqual(S.classify("https://x.com/home")["kind"], "web")
        c = S.classify("www.Example.com/Path/")
        self.assertEqual((c["kind"], c["ref"], c["site"]), ("web", "https://www.example.com/Path", "example.com"))
        self.assertEqual(S.classify("https://www.youtube.com/@channel")["kind"], "web")
        img = self.src / "صورة.PNG"
        img.write_bytes(b"\x89PNG data")
        self.assertEqual(S.classify(str(img))["kind"], "image")
        doc = self.src / "x.pdf"
        doc.write_bytes(b"%PDF")
        self.assertEqual(S.classify(str(doc))["kind"], "file")
        self.assertEqual(S.classify("فكرة عن الافتتاح")["kind"], "text")
        self.assertEqual(S.classify("https://example.com", as_text=True)["kind"], "text")
        with self.assertRaises(S.StoreError):
            S.classify("   ")

    def test_id_stability(self):
        a = S.item_id(S.classify("https://www.example.com/a/b/?utm_source=x&page=2#frag"))
        b = S.item_id(S.classify("http://example.com:80/a/b?page=2"))
        c = S.item_id(S.classify("https://EXAMPLE.com/a/b?page=2&fbclid=zz"))
        self.assertEqual(a, b)
        self.assertEqual(a, c)
        self.assertTrue(a.startswith("w-") and len(a) == 12)
        self.assertNotEqual(a, S.item_id(S.classify("https://example.com/a/b?page=3")))
        self.assertEqual(S.item_id(S.classify("https://youtu.be/Vid00000001")), "yt-Vid00000001")
        self.assertEqual(S.item_id({"kind": "youtube", "ref": "https://www.youtube.com/watch?v=Vid00000001"}),
                         "yt-Vid00000001")
        # كل مفاتيح الاستعلام عدا مفاتيح التتبع، مرتبة؛ والمعرّف لا يعتمد على الإعدادات
        self.assertEqual(S.normalize_url("https://Example.com/x?b=2&utm_medium=m&a=1&z=3&gclid=g"),
                         "https://example.com/x?a=1&b=2&z=3")
        before = S.item_id(S.classify("https://example.com/k?zz=1"))
        (self.root / "config" / "browsing.json").write_text('{"deny_query_keys": ["zz"]}', encoding="utf-8")
        self.assertEqual(S.item_id(S.classify("https://example.com/k?zz=1")), before)
        self.assertNotEqual(before, S.item_id(S.classify("https://example.com/k?zz=2")))
        self.assertEqual(S.normalize_url("https://example.com/"), "https://example.com/")


class TestAdd(Base):
    def test_add_and_dedupe(self):
        r1 = inbox.add_one("https://example.com/article", via="hub", note="للمقاطع", cat="ai", first=True, to="clips")
        self.assertTrue(r1["created"])
        self.assertEqual(r1["status"], "pending")
        r2 = inbox.add_one("https://www.example.com/article/#x", via="hub")
        self.assertFalse(r2["created"])
        self.assertIn("موجودة من قبل", r2["message"])
        rows = self.lines(self.inbox_file())
        self.assertEqual(len(rows), 1)
        it = rows[0]
        self.assertEqual(it["id"], r1["id"])
        self.assertEqual((it["via"], it["status_by"], it["priority"], it["hints"], it["cat"]),
                         ("hub", "owner", 1, ["clips"], "ai"))
        self.assertNotIn("note", it)
        cs = S.comments(r1["id"])
        self.assertEqual([(c["by"], c["text"], c["via"]) for c in cs], [("owner", "للمقاطع", "hub")])

    def test_readd_candidate_promotes(self):
        r = inbox.add_one("https://example.com/c", via="browsing", candidate=True)
        self.assertEqual(r["status"], "candidate")
        r2 = inbox.add_one("https://example.com/c", via="chat", note="اعتمدها", first=True)
        self.assertFalse(r2["created"])
        self.assertEqual(r2["status"], "pending")
        it = S.find(r["id"])
        self.assertEqual((it["status"], it["status_by"], it["priority"]), ("pending", "owner", 1))
        self.assertEqual(len(S.comments(r["id"])), 1)

    def test_candidate_add(self):
        r = inbox.add_one("https://www.youtube.com/watch?v=BBBBBBBBBBB", via="youtube-history", candidate=True,
                          meta={"title": " عنوان ", "channel": "قناة", "duration": "10:00", "watched": "2026-11-17",
                                "title_shown": "ظاهر", "bogus": "x"})
        it = S.find(r["id"])
        self.assertEqual((it["status"], it["status_by"], it["via"]), ("candidate", "baidar", "youtube-history"))
        self.assertEqual((it["title"], it["channel"], it["duration"], it["watched"], it["title_shown"]),
                         ("عنوان", "قناة", "10:00", "2026-11-17", "ظاهر"))
        self.assertNotIn("bogus", it)
        # المرشّحة لا تُرقّي الموجود ولا تغيّره
        before = (self.root / "intake" / "2026-11-16-youtube-history.jsonl").read_bytes()
        r2 = inbox.add_one("https://youtu.be/Vid00000001", candidate=True, first=True, cat="hist")
        self.assertFalse(r2["created"])
        self.assertEqual(r2["status"], "pending")
        self.assertEqual((self.root / "intake" / "2026-11-16-youtube-history.jsonl").read_bytes(), before)
        S.update_item("yt-Vid00000001", {"status": "deferred"})
        r3 = inbox.add_one("Vid00000001", candidate=True, as_youtube=True)
        self.assertEqual(r3["status"], "deferred")
        self.assertIn("موجودة من قبل", r3["message"])

    def test_api_candidate_and_meta(self):
        resp, code = self.api({"op": "add", "via": "youtube-history", "candidate": True, "items": [
            {"value": "https://www.youtube.com/watch?v=CCCCCCCCCCC", "title": "ع", "channel": "ق",
             "channel_url": "https://www.youtube.com/@q", "duration": "1:00", "site": "youtube.com"},
            {"value": "https://example.com/p", "candidate": False, "title": "صفحة", "site": "مثال"}]})
        self.assertEqual(code, 0, resp)
        self.assertEqual([r["status"] for r in resp["results"]], ["candidate", "pending"])
        it = S.find("yt-CCCCCCCCCCC")
        self.assertEqual((it["channel_url"], it["status_by"]), ("https://www.youtube.com/@q", "baidar"))
        self.assertEqual(S.find(resp["results"][1]["id"])["site"], "مثال")
        with mock.patch.object(inbox, "fetch_meta", side_effect=AssertionError("لا جلب")):
            resp, code = self.api({"op": "add", "fetch": True, "items": [{"value": "https://example.com/q", "title": "معروف"}]})
        self.assertEqual(code, 0, resp)

    def test_cli_title_and_candidate(self):
        code, out, err = self.cli("add", "https://example.com/t", "--title", "عنوان يدوي", "--candidate", "--via", "chat")
        self.assertEqual(code, 0, err)
        it = S.find("https://example.com/t")
        self.assertEqual((it["title"], it["status"]), ("عنوان يدوي", "candidate"))
        code, out, err = self.cli("add", "https://example.com/u1", "https://example.com/u2", "--title", "x")
        self.assertEqual(code, 0)
        self.assertIn("--title", err)
        self.assertIsNone(S.find("https://example.com/u1")["title"])

    def test_add_file_and_text(self):
        src = self.src / "تقرير: نهائي?.pdf"
        src.write_bytes(b"%PDF-1.4 data")
        r = inbox.add_one(str(src), via="hub")
        it = S.find(r["id"])
        self.assertEqual(it["kind"], "file")
        self.assertTrue(it["ref"].startswith("intake/files/") and it["ref"].endswith(".pdf"))
        self.assertNotIn(":", it["ref"].split("/")[-1])
        self.assertEqual((self.root / it["ref"]).read_bytes(), b"%PDF-1.4 data")
        self.assertTrue(src.exists())
        self.assertEqual(r["id"], "f-" + S.sha10(b"%PDF-1.4 data"))
        other = self.src / "b" / "تقرير: نهائي?.pdf"
        other.parent.mkdir()
        other.write_bytes(b"different")
        it2 = S.find(inbox.add_one(str(other))["id"])
        self.assertTrue(it2["ref"].endswith("-2.pdf"), it2["ref"])
        long_text = "سطر طويل " * 600
        r = inbox.add_one(long_text, as_text=True)
        it = S.find(r["id"])
        self.assertTrue(it["ref"].endswith(".txt"))
        self.assertNotIn("text", it)
        self.assertEqual((self.root / it["ref"]).read_text(encoding="utf-8"), long_text.strip())
        short = S.find(inbox.add_one("فكرة قصيرة", as_text=True)["id"])
        self.assertEqual((short["ref"], short["text"], short["kind"]), ("", "فكرة قصيرة", "text"))
        with mock.patch.object(S, "MAX_FILE_BYTES", 5):
            with self.assertRaises(S.StoreError) as cm:
                inbox.add_one(str(src))
            self.assertEqual(cm.exception.code, "too_large")


class TestLegacyAndUpdate(Base):
    def test_legacy_found_and_preserved(self):
        path = self.root / "intake" / "2026-11-16-youtube-history.jsonl"
        before = path.read_bytes().split(b"\n")
        it = S.find("yt-Vid00000002")
        self.assertEqual(it["title"], "قديم ثانٍ")
        self.assertIsNotNone(S.find("Vid00000002"))
        S.update_item("yt-Vid00000001", {"status": "deferred", "priority": 1}, by="owner")
        after = path.read_bytes().split(b"\n")
        self.assertEqual(len(before), len(after))
        self.assertEqual(before[1:], after[1:])
        obj = json.loads(after[0])
        self.assertEqual(list(obj)[:len(LEGACY[0])], list(LEGACY[0]))
        self.assertEqual(list(obj)[len(LEGACY[0]):], ["priority", "status_at", "status_by"])
        self.assertEqual((obj["status"], obj["status_by"]), ("deferred", "owner"))
        self.assertNotIn("id", obj)
        S.update_item("yt-AAAAAAAAAAA", {"status": "harvested"}, by="baidar")
        self.assertEqual(S.find("yt-AAAAAAAAAAA")["harvested_at"], S.today())
        with self.assertRaises(S.StoreError) as cm:
            S.update_item("yt-nothing", {"status": "pending"})
        self.assertEqual(cm.exception.code, "not_found")

    def test_bad_line_kept(self):
        path = self.root / "intake" / "2026-11-16-youtube-history.jsonl"
        path.write_bytes(path.read_bytes() + b"{not json\n")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            items = S.load_items()
            S.update_item("yt-AAAAAAAAAAA", {"rank": 3})
        self.assertEqual(len(items), 3)
        self.assertIn("غير صالح", err.getvalue())
        self.assertIn(b"{not json", path.read_bytes())

    def test_relocate_when_file_changed(self):
        it = S.find("yt-AAAAAAAAAAA")
        path = self.root / "intake" / it["_file"]
        path.write_bytes(b"\n" + path.read_bytes())  # تغيّر الملف تحته
        with mock.patch.object(S, "find", return_value=it):
            S.update_item("yt-AAAAAAAAAAA", {"rank": 5})
        self.assertEqual(S.find("yt-AAAAAAAAAAA")["rank"], 5)


class TestControl(Base):
    def test_comments_append(self):
        inbox.comment("yt-Vid00000001", "أول")
        inbox.comment("yt-Vid00000001", "رد", by="baidar")
        inbox.comment("yt-AAAAAAAAAAA", "سؤال")
        raw = (self.root / "intake" / "comments.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(raw), 3)
        self.assertEqual([c["text"] for c in S.comments("yt-Vid00000001")], ["أول", "رد"])
        self.assertEqual(inbox.stats()["comments_waiting"], 1)
        with self.assertRaises(S.StoreError):
            inbox.comment("yt-missing", "x")

    def test_set_validations(self):
        for kw, code in (({"status": "gone"}, "bad_request"), ({"cat": "nope"}, "bad_request"),
                         ({"to": "clips,unknown"}, "bad_request"), ({"to": "claude-project"}, "bad_request")):
            with self.assertRaises(S.StoreError) as cm:
                inbox.set_items(["yt-Vid00000001"], **kw)
            self.assertEqual(cm.exception.code, code)
        with self.assertRaises(S.StoreError) as cm:
            inbox.set_items(["yt-Vid00000001"], to="unknown")
        self.assertIn("clips", cm.exception.message)
        with self.assertRaises(S.StoreError) as cm:
            inbox.set_items(["yt-Vid00000001", "yt-missing"], status="deferred")
        self.assertEqual(cm.exception.code, "not_found")
        self.assertEqual(S.find("yt-Vid00000001")["status"], "pending")
        out = inbox.set_items(["yt-Vid00000001"], to="clips,poster", first=True, rank=2, cat="craft")
        self.assertEqual((out[0]["hints"], out[0]["priority"], out[0]["rank"], out[0]["cat"]),
                         (["clips", "poster"], 1, 2, "craft"))
        code, _, _ = self.cli("set", "yt-Vid00000001", "--to", "none", "--normal")
        self.assertEqual(code, 0)
        it = S.find("yt-Vid00000001")
        self.assertEqual((it["hints"], it["priority"]), ([], 0))
        code, _, err = self.cli("defer", "yt-Vid00000001", "--note", "بعد أسبوع")
        self.assertEqual(code, 0, err)
        it = S.find("yt-Vid00000001")
        self.assertEqual((it["status"], it["note"]), ("deferred", "بعد أسبوع"))
        code, _, _ = self.cli("cancel", "yt-Vid00000001")
        self.assertEqual(S.find("yt-Vid00000001")["status"], "cancelled")
        code, _, _ = self.cli("restore", "yt-Vid00000001")
        self.assertEqual(S.find("yt-Vid00000001")["status"], "pending")
        code, _, err = self.cli("set", "yt-Vid00000001", "--status", "bad")
        self.assertEqual(code, 1)
        self.assertIn("حالة غير معروفة", err)

    def test_list_filter_and_sort(self):
        inbox.add_one("https://example.com/new", via="hub")
        inbox.add_one("https://example.com/cand", via="browsing", candidate=True)
        S.update_item("yt-AAAAAAAAAAA", {"rank": 3})
        S.update_item("yt-Vid00000001", {"status": "cancelled"})
        total, items = inbox.list_items()
        ids = [i["id"] for i in items]
        self.assertNotIn("yt-Vid00000002", ids)  # harvested مخفية
        self.assertNotIn("yt-Vid00000001", ids)  # cancelled مخفية
        self.assertEqual(ids[0], "yt-AAAAAAAAAAA")  # rank أعلى
        self.assertEqual(total, 3)
        # نفس التاريخ: ترتيب الملف (…-browsing قبل …-inbox) ثم السطر، والقديم (2026-11-16) بعدهما
        self.assertEqual(ids[1:], [S.find("https://example.com/cand")["id"], S.find("https://example.com/new")["id"]])
        total, items = inbox.list_items(all_=True)
        self.assertEqual(total, 5)
        total, items = inbox.list_items(status="cancelled")
        self.assertEqual([i["id"] for i in items], ["yt-Vid00000001"])
        total, items = inbox.list_items(via="browsing")
        self.assertEqual(items[0]["status_label"], "مرشّحة")
        total, items = inbox.list_items(q="ثالث")
        self.assertEqual([i["id"] for i in items], ["yt-AAAAAAAAAAA"])
        total, items = inbox.list_items(limit=1)
        self.assertEqual((total, len(items)), (3, 1))
        code, out, _ = self.cli("list", "--limit", "2")
        self.assertEqual(code, 0)
        self.assertIn("المعروض 2 من 3", out)

    def test_stats(self):
        inbox.add_one("https://example.com/s", via="phone")
        st = inbox.stats()
        self.assertEqual(st["total"], 4)
        self.assertEqual(st["by_status"], {"pending": 3, "harvested": 1})
        self.assertEqual(st["by_via"], {"none": 3, "phone": 1})
        self.assertEqual(st["by_kind"], {"youtube": 3, "web": 1})
        code, out, _ = self.cli("stats")
        self.assertIn("تعليقات تنتظر البيدر: 0", out)


class TestApi(Base):
    def test_round_trips(self):
        resp, code = self.api({"op": "add", "via": "hub", "items": [
            {"value": "https://example.com/a", "note": "ملاحظة", "cat": "ai", "first": True, "to": ["clips"]},
            {"value": "   "},
            {"value": "فكرة", "as": "text"}]})
        self.assertEqual(code, 0, resp)
        self.assertTrue(resp["ok"])
        self.assertEqual(len(resp["results"]), 3)
        self.assertTrue(resp["results"][0]["created"])
        self.assertIn("error", resp["results"][1])
        self.assertEqual(resp["results"][2]["kind"], "text")
        wid = resp["results"][0]["id"]

        png = base64.b64encode(b"\x89PNG fake image").decode()
        resp, code = self.api({"op": "add_file", "via": "phone", "name": "لقطة.png", "content_base64": png, "note": "من الهاتف"})
        self.assertEqual(code, 0, resp)
        fid = resp["results"][0]["id"]
        self.assertEqual(resp["results"][0]["kind"], "image")
        self.assertTrue((self.root / S.find(fid)["ref"]).is_file())
        resp, code = self.api({"op": "add_file", "name": "x.png", "content_base64": png})
        self.assertFalse(resp["results"][0]["created"])

        p = self.src / "ملف.txt"
        p.write_text("محتوى", encoding="utf-8")
        resp, code = self.api({"op": "add_file", "via": "hub", "path": str(p)})
        self.assertEqual((code, resp["results"][0]["kind"]), (0, "file"))
        resp, code = self.api({"op": "add_file", "path": str(self.src / "missing.pdf")})
        self.assertEqual((code, resp["code"]), (1, "not_found"))
        resp, code = self.api({"op": "add_file", "name": "x", "content_base64": "@@@"})
        self.assertEqual(resp["code"], "bad_request")
        with mock.patch.object(S, "MAX_B64_BYTES", 4):
            resp, code = self.api({"op": "add_file", "name": "x.png", "content_base64": png})
        self.assertEqual(resp["code"], "too_large")

        resp, code = self.api({"op": "list", "status": ["pending"], "via": None, "kind": None, "cat": None,
                               "q": None, "since": None, "all": False, "limit": 100, "offset": 0})
        self.assertEqual(code, 0)
        first = resp["items"][0]
        self.assertEqual(first["id"], wid)
        for key in ("status_label", "kind_label", "cat_label", "report", "comments_count", "last_comment"):
            self.assertIn(key, first)
        self.assertNotIn("_file", first)
        self.assertEqual(first["last_comment"]["text"], "ملاحظة")

        resp, code = self.api({"op": "show", "id": wid})
        self.assertEqual((code, resp["item"]["id"], len(resp["comments"])), (0, wid, 1))
        resp, code = self.api({"op": "show", "id": "w-0000000000"})
        self.assertEqual((code, resp["ok"], resp["code"]), (1, False, "not_found"))

        resp, code = self.api({"op": "comment", "id": wid, "text": "ردّ", "by": "baidar", "via": "chat"})
        self.assertEqual((code, resp["comment"]["by"]), (0, "baidar"))
        resp, code = self.api({"op": "set", "ids": [wid, fid], "status": "deferred", "first": None, "rank": None,
                               "cat": None, "to": None, "note": "لاحقًا", "title": None, "by": "owner"})
        self.assertEqual(code, 0, resp)
        self.assertEqual([i["status"] for i in resp["items"]], ["deferred", "deferred"])
        resp, code = self.api({"op": "set", "ids": [wid], "first": False, "to": []})
        self.assertEqual((resp["items"][0]["priority"], resp["items"][0]["hints"]), (0, []))
        resp, code = self.api({"op": "stats"})
        self.assertEqual((code, resp["by_status"]["deferred"]), (0, 2))
        resp, code = self.api({"op": "daily_status"})
        self.assertEqual((code, resp["daily"], resp["running"]), (0, None, False))
        resp, code = self.api({"op": "meta"})
        self.assertEqual(code, 0)
        self.assertEqual([b["id"] for b in resp["branches"]], ["clips", "poster"])
        self.assertEqual(len(resp["statuses"]), 7)

        resp, code = self.api(b"{not json")
        self.assertEqual((code, resp["code"]), (1, "bad_request"))
        resp, code = self.api(b"[1,2]")
        self.assertEqual(resp["code"], "bad_request")
        resp, code = self.api({"op": "explode"})
        self.assertEqual((code, resp["code"]), (1, "bad_request"))
        with mock.patch.object(inbox, "stats", side_effect=RuntimeError("boom")):
            resp, code = self.api({"op": "stats"})
        self.assertEqual((code, resp["code"]), (1, "io"))

    def test_subprocess_stdout_is_one_json(self):
        env = dict(os.environ, BAIDAR_ROOT=str(self.root))
        for payload in (b'{"op":"add","items":[{"value":"https://example.com/z"}]}', b"garbage", b'{"op":"meta"}'):
            proc = subprocess.run([sys.executable, str(SCRIPTS / "inbox.py"), "api"], input=payload,
                                  capture_output=True, env=env, timeout=60)
            lines = proc.stdout.decode("utf-8").splitlines()
            self.assertEqual(len(lines), 1, proc.stdout)
            obj = json.loads(lines[0])
            self.assertIn("ok", obj)
            self.assertEqual(proc.returncode, 0 if obj["ok"] else 1)
            self.assertNotIn(b"Traceback", proc.stdout + proc.stderr)


class TestLock(Base):
    def lock_path(self):
        return self.root / "state" / "lock.json"

    def test_stale_lock_taken_over(self):
        self.lock_path().write_text(json.dumps({"holder": "other:1:x", "at": time.time() - 3600}), encoding="utf-8")
        r = inbox.add_one("https://example.com/l")
        self.assertTrue(r["created"])
        self.assertEqual(json.loads(self.lock_path().read_text(encoding="utf-8")), {"holder": None})

    def test_fresh_lock_yields_locked(self):
        self.lock_path().write_text(json.dumps({"holder": "other:1:x", "at": time.time()}), encoding="utf-8")
        with mock.patch.object(S, "LOCK_WAIT", 0.4):
            t0 = time.monotonic()
            resp, code = self.api({"op": "add", "items": [{"value": "https://example.com/l"}]})
            self.assertLess(time.monotonic() - t0, 5)
        self.assertEqual((code, resp["code"]), (1, "locked"))
        self.assertIsNone(S.find("https://example.com/l"))
        self.assertEqual(json.loads(self.lock_path().read_text(encoding="utf-8"))["holder"], "other:1:x")

    def test_reentrant(self):
        with S.lock():
            with S.lock():
                S.add_item({"kind": "text", "ref": "", "text": "x", "id": "t-1"})
            self.assertNotEqual(json.loads(self.lock_path().read_text(encoding="utf-8"))["holder"], None)
        self.assertEqual(json.loads(self.lock_path().read_text(encoding="utf-8")), {"holder": None})


class TestReviewRound(Base):
    def test_as_youtube_cli_api_and_intake_add(self):
        code, out, err = self.cli("add", "Vid00000001", "--as", "youtube", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["results"][0]["id"], "yt-Vid00000001")
        r = inbox.add_one("ZZZZZZZZZZZ")
        self.assertEqual(r["kind"], "text")
        resp, code = self.api({"op": "add", "items": [{"value": "BBBBBBBBBBB", "as": "youtube"},
                                                      {"value": "CCCCCCCCCCC"}]})
        self.assertEqual([x["kind"] for x in resp["results"]], ["youtube", "text"])
        import intake_add
        with mock.patch.object(inbox, "fetch_meta", return_value={"title": "عنوان"}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = intake_add.main(["DDDDDDDDDDD", "https://example.com/ia", "كلام", "--cat", "craft"])
        self.assertEqual(code, 0)
        it = S.find("yt-DDDDDDDDDDD")
        self.assertEqual((it["kind"], it["title"], it["cat"], it["via"]), ("youtube", "عنوان", "craft", "manual"))
        self.assertIsNotNone(S.find("https://example.com/ia"))
        self.assertIsNone(S.find("t-" + S.sha10("كلام".encode("utf-8"))))

    def test_sensitive_files_refused(self):
        def make(*parts):
            p = self.src.joinpath(*parts)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"secret " + str(p).encode("utf-8"))
            return p
        bad = [make(".env"), make("prod.env"), make(".env.local"), make("Secrets.JSON"), make("Login Data"),
               make("key4.db"), make("cert.PEM"), make("vault.kdbx"), make("id_ed25519.pub"),
               make(".ssh", "notes.txt"), make("AppData", "Local", "x.png"), make("WhatsApp", "Media", "a.jpg"),
               make(".claude", "cfg.txt")]
        for p in bad:
            with self.assertRaises(S.StoreError, msg=str(p)) as cm:
                inbox.add_one(str(p))
            self.assertEqual((cm.exception.code, cm.exception.message), ("bad_request", S.SENSITIVE_MSG))
            resp, code = self.api({"op": "add_file", "path": str(p)})
            self.assertEqual((code, resp["code"], resp["error"]), (1, "bad_request", S.SENSITIVE_MSG), p)
        resp, code = self.api({"op": "add_file", "path": "C:\\Users\\you\\AppData\\Roaming\\x.txt"})
        self.assertEqual(resp["error"], S.SENSITIVE_MSG)
        for name in (".env", "cookies.sqlite", "server.key", "id_rsa"):
            resp, code = self.api({"op": "add_file", "name": name, "content_base64": base64.b64encode(b"k").decode()})
            self.assertEqual((code, resp["code"]), (1, "bad_request"), name)
        code, out, err = self.cli("add", str(bad[0]))
        self.assertEqual(code, 1)
        self.assertIn("ملفات المفاتيح", err)
        ok = make("environment.txt")
        self.assertTrue(inbox.add_one(str(ok))["created"])
        self.assertEqual(list((self.root / "intake" / "files").iterdir()), [self.root / "intake" / "files" / f"{S.today()}-environment.txt"])

    def test_set_note_via(self):
        inbox.set_items(["yt-Vid00000001"], note="ملاحظة من الهاتف", via="phone")
        inbox.set_items(["yt-Vid00000001"], note="بلا طريق")
        resp, code = self.api({"op": "set", "ids": ["yt-Vid00000001"], "note": "من الإلكترون", "via": "hub"})
        self.assertEqual(code, 0, resp)
        code, _, err = self.cli("set", "yt-Vid00000001", "--note", "من الدردشة", "--via", "chat")
        self.assertEqual(code, 0, err)
        self.assertEqual([c["via"] for c in S.comments("yt-Vid00000001")], ["phone", "manual", "hub", "chat"])
        self.assertEqual(S.VIA_LABELS["hub"], "لوحة التطبيقات")

    def test_stats_ready_and_waiting(self):
        (self.root / "eye" / "AAAAAAAAAAA.md").write_text("محضر", encoding="utf-8")
        inbox.add_one("فكرة جاهزة", as_text=True)
        inbox.add_one("https://example.com/needs-reader")
        inbox.add_one("https://example.com/cand", candidate=True)
        st = inbox.stats()
        # pending: JAft (بلا محضر)، AAAA (له محضر)، النص، الصفحة
        self.assertEqual((st["ready"], st["waiting_reader"]), (2, 2))
        resp, _ = self.api({"op": "stats"})
        self.assertEqual((resp["ready"], resp["waiting_reader"]), (2, 2))
        code, out, _ = self.cli("stats")
        self.assertIn("جاهزة للحصاد: 2", out)
        self.assertIn("تنتظر القراءة: 2", out)


class TestNoDeletion(Base):
    def test_full_cycle_never_deletes_in_root(self):
        root = str(self.root.resolve())

        def inside(p):
            try:
                return os.path.abspath(os.fspath(p)).startswith(root)
            except TypeError:
                return False

        def guard(orig):
            def f(p, *a, **k):
                if inside(p):
                    raise AssertionError(f"محاولة حذف داخل الجذر: {p}")
                return orig(p, *a, **k)
            return f

        orig_unlink = Path.unlink

        def path_unlink(self_, *a, **k):
            if inside(self_):
                raise AssertionError(f"محاولة حذف داخل الجذر: {self_}")
            return orig_unlink(self_, *a, **k)

        img = self.src / "a.png"
        img.write_bytes(b"img")
        with mock.patch("os.remove", guard(os.remove)), mock.patch("os.unlink", guard(os.unlink)), \
                mock.patch("os.rmdir", guard(os.rmdir)), mock.patch("shutil.rmtree", guard(shutil.rmtree)), \
                mock.patch.object(Path, "unlink", path_unlink):
            r = inbox.add_one("https://example.com/nd", note="ت")
            inbox.add_one(str(img), via="hub")
            inbox.add_one("نص " * 2000, as_text=True)
            inbox.set_items([r["id"]], status="deferred", note="سبب")
            inbox.set_items([r["id"]], status="cancelled")
            inbox.comment(r["id"], "تعليق")
            inbox.list_items(all_=True)
            inbox.stats()
            self.api({"op": "add_file", "name": "b.png", "content_base64": base64.b64encode(b"zz").decode()})
            self.api({"op": "set", "ids": ["yt-Vid00000001"], "status": "harvested"})
        self.assertEqual(S.find(r["id"])["status"], "cancelled")
        self.assertEqual(list((self.root / "intake").glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
