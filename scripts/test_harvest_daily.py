"""اختبارات الحصاد اليومي المحلي: الدفعات والحد اليومي، والكلام مع خادم الواجهة."""

import contextlib
import io
import json
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402
import harvest_daily as H  # noqa: E402
import inbox  # noqa: E402
from test_server import TOKEN, ServerBase  # noqa: E402


class TestHarvestDaily(ServerBase):
    def setUp(self):
        super().setUp()
        self.base = f"http://127.0.0.1:{self.port}"
        (self.root / "config" / "server.json").write_text(json.dumps({"port": self.port}), encoding="utf-8")
        (self.root / "config" / "daily.json").write_text(json.dumps({"harvest_per_day": 5}), encoding="utf-8")
        self.asked = []

    def fake_ask(self, base, token, text, new, timeout):
        self.asked.append((text, new))
        return {"status": "done", "reply": "تم", "ms": 5}

    def run_main(self, *argv, counts=None):
        out, err = io.StringIO(), io.StringIO()
        seq = iter(counts or [])
        patches = [mock.patch.object(H, "ask_manager", side_effect=self.fake_ask),
                   mock.patch.object(H, "fetch_token", return_value="t")]
        if counts:
            patches.append(mock.patch.object(H, "counts", side_effect=lambda: next(seq)))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            code = H.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def state(self):
        return json.loads((self.root / "state" / "harvest.json").read_text(encoding="utf-8"))

    def test_batches_stop_at_daily_cap(self):
        code, out, err = self.run_main(counts=[(7, 0), (3, 4), (2, 5), (2, 5)])
        self.assertEqual(code, 0, err)
        self.assertEqual([new for _text, new in self.asked], [True, False])  # الأولى فقط تبدأ محادثة جديدة
        self.assertIn("احصد 4 ", self.asked[0][0])
        self.assertIn("احصد 1 ", self.asked[1][0])
        st = self.state()
        self.assertEqual([b["harvested"] for b in st["batches"]], [4, 1])
        self.assertEqual((st["harvested_today"], st["ready_after"], st["error"]), (5, 2, None))
        self.assertIn("حصيلة اليوم 5 من 5", out)

    def test_no_progress_is_not_repeated(self):
        code, out, err = self.run_main(counts=[(3, 0), (3, 0), (3, 0)])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.asked), 1)

    def test_skips_without_calling_the_manager(self):
        code, out, err = self.run_main(counts=[(3, 5), (3, 5)])
        self.assertEqual(self.state()["skipped"], H.CAP_REACHED)
        code, out, err = self.run_main(counts=[(0, 0), (0, 0)])
        self.assertEqual(self.state()["skipped"], H.NOTHING_READY)
        with mock.patch.object(inbox, "daily_status", return_value={"running": True}):
            code, out, err = self.run_main(counts=[(3, 0), (3, 0)])
        self.assertEqual(self.state()["skipped"], H.ROUND_RUNNING)
        self.assertEqual(self.asked, [])
        (self.root / "state" / "harvest.json").unlink()
        code, out, err = self.run_main("--dry-run", counts=[(7, 1), (7, 1)])
        self.assertEqual(code, 0)
        self.assertIn("كان سيُطلب حصاد 4 مادة", out)
        self.assertFalse((self.root / "state" / "harvest.json").exists())
        self.assertEqual(self.asked, [])

    def test_server_down_is_reported(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        (self.root / "config" / "server.json").write_text(json.dumps({"port": closed}), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(H, "counts", return_value=(2, 0)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = H.main([])
        self.assertEqual(code, 1)
        self.assertIn("خادم الواجهة لا يعمل", out.getvalue())

    def test_talks_to_the_real_server(self):
        token = H.fetch_token(self.base)
        self.assertEqual(token, TOKEN)
        with mock.patch.object(H, "POLL_SECONDS", 0.05):
            job = H.ask_manager(self.base, token, H.MESSAGE.format(n=2), new=True, timeout=30)
        self.assertEqual(job["status"], "done")
        self.assertTrue(job["reply"])
        with self.assertRaises(RuntimeError):
            H.api(self.base, "wrong-token", {"op": "manager_history"})
        self.assertEqual(H.server_settings(), (self.port, 20 * 60 + 120))

    def test_counts_come_from_the_inbox(self):
        ready, done = H.counts()
        self.assertEqual((ready, done), (inbox.stats()["ready"], 0))
        item = next(it for it in S.load_items() if it.get("status") == "pending")
        S.update_item(S.item_id(item), {"status": "harvested"}, by="baidar")
        self.assertEqual(H.counts()[1], 1)


if __name__ == "__main__":
    unittest.main()
