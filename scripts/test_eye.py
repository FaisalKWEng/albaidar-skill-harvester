"""اختبارات العين: ترتيب المفاتيح، والتوقف عند الرفض قبل المشاهدة."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eye_gemini as E  # noqa: E402

KEY_A = "A" * 30
KEY_B = "B" * 30
KEY_C = "C" * 30


def refusal(code: int) -> RuntimeError:
    err = RuntimeError(f"جيميناي رفض الطلب ({code}): no")
    err.http_code = code
    err.stop = code in E.STOP_CODES
    return err


class TestEye(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="baidar-eye-root-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "intake").mkdir()
        (self.root / "eye").mkdir()
        rows = [{"id": f"yt-Vid0000000{n}", "kind": "youtube", "video_id": f"Vid0000000{n}", "status": "pending",
                 "title": f"t{n}", "duration": "3:00"} for n in (1, 2, 3)]
        (self.root / "intake" / "a.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        for name, value in (("ROOT", self.root), ("INTAKE_DIR", self.root / "intake"),
                            ("EYE_DIR", self.root / "eye"), ("DEFAULT_KEY_FILES", (self.root / ".env",))):
            patcher = mock.patch.object(E, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        clean = {k: v for k, v in os.environ.items()
                 if not (E.LOOSE_KEY_NAME.search(k) or k in ("KEYS_FILE", "GEMINI_MODEL", "GEMINI_API_BASE"))}
        patcher = mock.patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with mock.patch.object(sys, "argv", ["eye_gemini.py", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                E.main()
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_own_key_wins_in_env_and_in_file(self):
        os.environ["GEMINI_API_KEY"] = KEY_A
        self.assertEqual(E.find_gemini_key()[:2], (KEY_A, "GEMINI_API_KEY"))
        os.environ[E.OWN_KEY_NAME] = KEY_B
        self.assertEqual(E.find_gemini_key()[:2], (KEY_B, E.OWN_KEY_NAME))
        del os.environ["GEMINI_API_KEY"], os.environ[E.OWN_KEY_NAME]
        shared = self.root / "shared.env"
        shared.write_text(f"GEMINI_API_KEY={KEY_C}\n", encoding="utf-8")
        (self.root / ".env").write_text(f"KEYS_FILE={shared}\n{E.OWN_KEY_NAME}={KEY_B}\n", encoding="utf-8")
        E.load_local_env()
        key, name, source, _checked = E.find_gemini_key()
        self.assertEqual((key, name), (KEY_B, E.OWN_KEY_NAME))
        self.assertNotIn("shared.env", source)

    def test_check_key_never_prints_the_key(self):
        os.environ[E.OWN_KEY_NAME] = KEY_B
        code, out, err = self.run_main("--check-key")
        self.assertEqual(code, 0)
        self.assertIn("المفتاح الخاص بالعين", out)
        self.assertNotIn(KEY_B, out + err)

    def test_refusal_stops_the_batch_and_is_not_counted(self):
        os.environ[E.OWN_KEY_NAME] = KEY_B
        os.environ["GEMINI_API_KEY"] = KEY_A
        calls = []

        def fake_post(api_key, model, body, timeout):
            calls.append(api_key)
            raise refusal(402)

        with mock.patch.object(E, "post_gemini", side_effect=fake_post), \
                mock.patch.object(E, "fetch_thumbnail", return_value=None):
            code, out, err = self.run_main("--next", "3")
        self.assertEqual(code, 1)
        self.assertEqual(calls, [KEY_B])  # محاولة واحدة، بالمفتاح الخاص، وبلا انتقال إلى مفتاح آخر
        self.assertIn("الخلاصة: 0 محضر، 0 تخطٍّ، 1 فشل.", out)
        self.assertIn("لا تُحتسب: 1", out)
        self.assertIn("توقفت العين:", out)
        self.assertIn("بقي 2 بلا محاولة", out)
        self.assertEqual(list((self.root / "eye").glob("*.md")), [])
        self.assertNotIn(KEY_B, out + err)

    def test_ordinary_failure_is_counted_and_batch_continues(self):
        os.environ[E.OWN_KEY_NAME] = KEY_B
        ok = {"candidates": [{"content": {"parts": [{"text": "محضر"}]}, "finishReason": "STOP"}]}
        with mock.patch.object(E, "post_gemini", side_effect=[refusal(500), ok, ok]), \
                mock.patch.object(E, "fetch_thumbnail", return_value=None):
            code, out, err = self.run_main("--next", "3")
        self.assertEqual(code, 1)
        self.assertIn("الخلاصة: 2 محضر، 0 تخطٍّ، 1 فشل.", out)
        self.assertNotIn("لا تُحتسب", out)
        self.assertNotIn("توقفت العين", out)
        self.assertEqual(len(list((self.root / "eye").glob("*.md"))), 2)

    def test_http_errors_mark_what_stops(self):
        import urllib.error

        def boom(code):
            return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(json.dumps(
                {"error": {"message": f"denied {KEY_B}"}}).encode("utf-8")))

        for code, stop in ((402, True), (429, True), (401, True), (403, True), (400, False), (500, False)):
            with mock.patch.object(E.urllib.request, "urlopen", side_effect=boom(code)):
                with self.assertRaises(RuntimeError) as ctx:
                    E.post_gemini(KEY_B, "m", {}, 5)
            self.assertEqual((ctx.exception.http_code, ctx.exception.stop), (code, stop))
            self.assertNotIn(KEY_B, str(ctx.exception))
        with mock.patch.object(E.urllib.request, "urlopen", side_effect=urllib.error.URLError("getaddrinfo failed")):
            with self.assertRaises(RuntimeError) as ctx:
                E.post_gemini(KEY_B, "m", {}, 5)
        self.assertTrue(ctx.exception.stop)
        self.assertIn("تعذّر الاتصال", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
