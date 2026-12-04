"""اختبارات الجولة اليومية (daily.py). جذر مؤقت، ملف تصفح اصطناعي، وخادم صفحات محلي."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402
import daily as D  # noqa: E402
import inbox  # noqa: E402
from test_history import firefox_db  # noqa: E402
from test_page_reader import Base as PageBase  # noqa: E402


class FakeClock:
    """ساعة للاختبار: النوم يقدّم الوقت ولا ينتظر."""

    def __init__(self):
        self.now = 0.0
        self.naps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.naps.append(seconds)
        self.now += seconds


class TestDaily(PageBase):
    def setUp(self):
        super().setUp()
        (self.root / "logs").mkdir()
        self.prof = Path(tempfile.mkdtemp(prefix="baidar-prof-"))
        self.addCleanup(shutil.rmtree, self.prof, True)
        now = time.time()
        firefox_db(self.prof / "places.sqlite", [
            ("https://example.com/one", "مقالة أولى من السجل", [(now - 600, 1)], 0),
            ("https://example.com/two", "مقالة ثانية من السجل", [(now - 500, 1), (now - 400, 1)], 0),
            ("https://accounts.google.com/x", "حساب جوجل خاص بي", [(now - 300, 1)], 0),
        ])
        (self.root / "config" / "browsing.json").write_text(json.dumps({
            "browsers": [], "extra_profiles": [{"kind": "firefox", "path": str(self.prof / "places.sqlite"), "name": "t"}]}),
            encoding="utf-8")
        (self.root / "config" / "daily.json").write_text(json.dumps({
            "history": True, "pages_per_day": 3, "eye_per_day": 2, "eye_max_minutes": 60}), encoding="utf-8")

    def run_daily(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = D.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def state(self):
        return json.loads((self.root / "state" / "daily.json").read_text(encoding="utf-8"))

    def pages(self):
        return sorted(p.name for p in (self.root / "pages").glob("*.md"))

    def test_rounds_caps_and_idempotence(self):
        self.add("/article")
        self.add("/cp1256")
        code, out, err = self.run_daily("--no-eye")
        self.assertEqual(code, 0, err)
        st = self.state()
        for key in ("started", "finished", "host", "dry_run", "history", "pages", "eye", "errors", "today"):
            self.assertIn(key, st)
        self.assertEqual(st["errors"], [])
        self.assertFalse(st["dry_run"])
        self.assertEqual(st["history"]["written"], 2)
        self.assertEqual(st["history"]["excluded"], {"denied_domain": 1})
        self.assertEqual(st["pages"]["read"], 2)
        self.assertTrue(st["eye"]["skipped"])
        self.assertEqual(st["today"], {"date": S.today(), "eye_done": 0, "pages_done": 2, "rounds": 1})
        self.assertEqual(len(self.pages()), 2)
        log = (self.root / "logs" / f"daily-{S.today()}.log").read_text(encoding="utf-8")
        self.assertIn("سجل التصفح", log)
        self.assertNotIn("accounts.google.com", log)
        self.assertIn("الجولة اليومية", out)
        self.assertEqual(json.loads((self.root / "state" / "daily-lock.json").read_text(encoding="utf-8")), {"holder": None})

        # جولة ثانية في اليوم نفسه: الباقي صفحة واحدة فقط، والسجل لا يضيف جديدًا
        self.add("/thin")
        self.add("/redirect")
        browsing = (self.root / "intake" / f"{S.today()}-browsing.jsonl").read_bytes()
        code, out, err = self.run_daily("--no-eye")
        self.assertEqual(code, 0, err)
        st = self.state()
        self.assertEqual(st["pages"]["allowed"], 1)
        self.assertEqual(st["pages"]["read"], 1)
        self.assertEqual(st["history"]["written"], 0)
        self.assertEqual(st["today"]["pages_done"], 3)
        self.assertEqual(st["today"]["rounds"], 2)
        self.assertEqual(len(self.pages()), 3)
        self.assertEqual((self.root / "intake" / f"{S.today()}-browsing.jsonl").read_bytes(), browsing)

        # الثالثة: بلغ حد اليوم
        code, out, err = self.run_daily("--no-eye", "--no-history")
        st = self.state()
        self.assertEqual(st["pages"]["reason"], D.CAP_REACHED)
        self.assertIn(D.CAP_REACHED, out)
        self.assertEqual(len(self.pages()), 3)
        # --ignore-caps يعمل الحصة كاملة
        code, out, err = self.run_daily("--no-eye", "--no-history", "--ignore-caps")
        self.assertEqual(self.state()["pages"]["read"], 1)
        self.assertEqual(len(self.pages()), 4)

    def test_counters_reset_on_new_day(self):
        S.write_json(self.root / "state" / "daily.json",
                     {"today": {"date": "2000-01-01", "eye_done": 9, "pages_done": 9, "rounds": 9}})
        self.add("/article")
        self.run_daily("--no-eye", "--no-history")
        self.assertEqual(self.state()["today"], {"date": S.today(), "eye_done": 0, "pages_done": 1, "rounds": 1})

    def test_live_lock(self):
        S.write_json(self.root / "state" / "daily-lock.json", {"holder": "other:1:x", "at": time.time() - 60})
        code, out, err = self.run_daily("--no-eye")
        self.assertEqual(code, 1)
        self.assertIn("جولة أخرى تعمل الآن", err)
        self.assertFalse((self.root / "state" / "daily.json").exists())
        resp, _ = inbox.run_api(b'{"op":"daily_status"}')
        self.assertTrue(resp["running"])
        # قفل متروك أقدم من ساعتين يؤخذ
        S.write_json(self.root / "state" / "daily-lock.json", {"holder": "other:1:x", "at": time.time() - 3 * 3600})
        code, out, err = self.run_daily("--no-eye", "--no-history", "--no-pages")
        self.assertEqual(code, 0, err)

    def test_dry_run(self):
        self.add("/article")
        real = {"started": "x", "dry_run": False, "today": {"date": S.today(), "eye_done": 1, "pages_done": 1, "rounds": 1}}
        S.write_json(self.root / "state" / "daily.json", real)
        intake_before = {p.name: p.read_bytes() for p in (self.root / "intake").iterdir()}
        code, out, err = self.run_daily("--dry-run", "--no-eye")
        self.assertEqual(code, 0, err)
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / "intake").iterdir()}, intake_before)
        self.assertEqual(self.pages(), [])
        self.assertFalse((self.root / "state" / "browsing.json").exists())
        self.assertEqual(self.state(), real)  # ملخص الجولة الحقيقية لا يُمس
        st = json.loads((self.root / "state" / "daily-dry.json").read_text(encoding="utf-8"))
        self.assertTrue(st["dry_run"])
        self.assertEqual(st["history"]["kept"], 2)
        self.assertEqual(st["pages"]["dry"], 1)
        self.assertEqual(st["today"], real["today"])  # لا تغيّر في العدّادات
        self.assertTrue((self.root / "logs" / f"daily-{S.today()}.log").exists())

    def test_eye_step_and_cap(self):
        fake = Path(tempfile.mkdtemp(prefix="baidar-eye-"))
        self.addCleanup(shutil.rmtree, fake, True)
        script = fake / "eye_gemini.py"
        script.write_text(
            "import os, sys\n"
            "sys.stdout.reconfigure(encoding='utf-8')\n"
            "n = sys.argv[sys.argv.index('--next') + 1]\n"
            "print('root=' + os.environ['BAIDAR_ROOT'])\n"
            "print('next=' + n)\n"
            "print(f'الخلاصة: {n} محضر، 0 تخطٍّ، 0 فشل.')\n", encoding="utf-8")
        with mock.patch.object(D, "EYE_SCRIPT", script), mock.patch.object(D, "network_ready", return_value=True):
            code, out, err = self.run_daily("--no-history", "--no-pages")
            st = self.state()
            self.assertEqual((st["eye"]["done"], st["eye"]["exit_code"], st["today"]["eye_done"]), (2, 0, 2))
            self.assertIn("next=2", st["eye"]["output_tail"])
            self.assertIn(f"root={self.root}", st["eye"]["output_tail"])
            code, out, err = self.run_daily("--no-history", "--no-pages")
            self.assertEqual(self.state()["eye"]["reason"], D.CAP_REACHED)
            script.write_text("import sys\nprint('boom')\nsys.exit(1)\n", encoding="utf-8")
            code, out, err = self.run_daily("--no-history", "--no-pages", "--ignore-caps")
        self.assertEqual(code, 0)
        st = self.state()
        self.assertEqual(st["eye"]["exit_code"], 1)
        self.assertEqual(len(st["errors"]), 1)
        self.assertIn("خرجت برمز 1", st["errors"][0])

    def test_eye_refusal_is_not_counted(self):
        """رفض الرصيد أو الحصة أو المفتاح لا يأكل حد اليوم: جولة لاحقة في اليوم نفسه تعيد المحاولة."""
        fake = Path(tempfile.mkdtemp(prefix="baidar-eye-"))
        self.addCleanup(shutil.rmtree, fake, True)
        script = fake / "eye_gemini.py"
        script.write_text(
            "import sys\n"
            "sys.stdout.reconfigure(encoding='utf-8')\n"
            "sys.stderr.reconfigure(encoding='utf-8')\n"
            "print('فشل: Vid00000001: جيميناي رفض الطلب (402): Your prepayment credits are depleted.', file=sys.stderr)\n"
            "print('الخلاصة: 0 محضر، 0 تخطٍّ، 1 فشل.')\n"
            "print('لا تُحتسب: 1')\n"
            "print('توقفت العين: جيميناي رفض الطلب (402): Your prepayment credits are depleted. بقي 1 بلا محاولة.')\n"
            "sys.exit(1)\n", encoding="utf-8")
        with mock.patch.object(D, "EYE_SCRIPT", script), mock.patch.object(D, "network_ready", return_value=True):
            self.run_daily("--no-history", "--no-pages")
            st = self.state()
            self.assertEqual((st["eye"]["failed"], st["eye"]["uncounted"], st["today"]["eye_done"]), (1, 1, 0))
            self.assertIn("المدفوع مسبقًا نفد", st["errors"][0])
            self.assertIn("لم يُحتسب", st["errors"][0])
            self.run_daily("--no-history", "--no-pages")
            self.assertNotEqual(self.state()["eye"].get("reason"), D.CAP_REACHED)

    def test_eye_waits_for_network_then_skips_uncounted(self):
        cfg = json.loads((self.root / "config" / "daily.json").read_text(encoding="utf-8"))
        cfg["eye_wait_network_seconds"] = 25
        (self.root / "config" / "daily.json").write_text(json.dumps(cfg), encoding="utf-8")
        clock = FakeClock()
        with mock.patch.object(D, "network_ready", return_value=False), mock.patch.object(D, "time", clock):
            code, out, err = self.run_daily("--no-history", "--no-pages")
        naps = clock.naps
        self.assertEqual(code, 0)
        st = self.state()
        self.assertEqual(st["eye"]["reason"], D.NO_NETWORK)
        self.assertEqual(st["today"]["eye_done"], 0)
        self.assertEqual(naps, [10, 10, 5])
        self.assertIn(D.NO_NETWORK, st["errors"][0])
        self.assertIn(f"العين: {D.NO_NETWORK}", out)

    def test_network_wait_returns_when_connected_and_can_be_disabled(self):
        log = []
        clock = FakeClock()
        with mock.patch.object(D, "network_ready", side_effect=[False, True]), mock.patch.object(D, "time", clock):
            self.assertTrue(D.wait_for_network(60, log.append))
        self.assertEqual(clock.naps, [10])
        self.assertIn("اتصلت الشبكة", log[-1])
        with mock.patch.dict(os.environ, {"GEMINI_API_BASE": "https://proxy.example/v1beta"}):
            self.assertEqual(D.eye_host(), "proxy.example")
        self.assertEqual(D.parse_eye_summary("الخلاصة: 1 محضر، 0 تخطٍّ، 2 فشل.\nلا تُحتسب: 5"),
                         {"done": 1, "skipped": 0, "failed": 2, "uncounted": 2})

    def test_eye_error_text(self):
        stop = "فشل: X: جيميناي رفض الطلب (429): quota\nتوقفت العين: جيميناي رفض الطلب (429): quota"
        self.assertIn("حدها", D.eye_error(1, {"done": 0, "failed": 1}, stop))
        self.assertIn("مرفوض", D.eye_error(1, {"done": 0, "failed": 1}, "توقفت العين: جيميناي رفض الطلب (403): no"))
        self.assertIn("تعذّر الاتصال", D.eye_error(1, {"done": 0, "failed": 1},
                                                  "توقفت العين: تعذّر الاتصال بجيميناي: getaddrinfo failed"))
        self.assertEqual(D.eye_error(1, {"done": 2, "failed": 1}, "فشل: X: The read operation timed out"),
                         "فشل 1 من 3 فيديو: انتهت مهلة انتظار جيميناي. ويُعاد في جولة تالية.")
        self.assertIn("حدها", D.eye_error(1, {"done": 0, "failed": 2}, "HTTP 429 quota"))
        self.assertIn("سجل الجولة", D.eye_error(1, {"done": 0, "failed": 1}, "فشل: X: 403"))
        self.assertIn("مهلة الجولة", D.eye_error(-1, {"done": 0, "failed": 0}, ""))

    def test_summary_first_line_readable(self):
        out = {"dry_run": False, "started": "2026-11-23T15:54:43+03:00", "finished": "2026-11-23T16:11:08+03:00",
               "history": None, "pages": None, "eye": None, "errors": [], "today": {}}
        self.assertEqual(D.summary_lines(out)[0], "الجولة اليومية: 23 نوفمبر، من 15:54 إلى 16:11 (16 دقيقة)")
        self.assertEqual(D.minutes_text(0), "أقل من دقيقة")
        self.assertEqual(D.minutes_text(2), "دقيقتان")
        self.assertEqual(D.minutes_text(5), "5 دقائق")
        out["finished"] = None
        self.assertIn("←", D.summary_lines(out)[0])

    def test_step_failure_isolated(self):
        self.add("/article")
        with mock.patch.object(D.history_collect, "collect", side_effect=RuntimeError("x")):
            code, out, err = self.run_daily("--no-eye")
        self.assertEqual(code, 0)
        st = self.state()
        self.assertEqual(len(st["errors"]), 1)
        self.assertEqual(st["pages"]["read"], 1)


if __name__ == "__main__":
    unittest.main()
