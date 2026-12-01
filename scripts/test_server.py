"""اختبارات خادم واجهة البيدر (server.py). تعمل على مجلدات مؤقتة ومنفذ عشوائي، وبرنامج كلود مزيّف."""

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402
import server  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
UI = SCRIPTS.parent / "ui"
TOKEN = "test-token-123"

ITEMS = [
    {"kind": "youtube", "ref": "https://www.youtube.com/watch?v=Vid00000001", "video_id": "Vid00000001",
     "format": "video", "title": "فيديو أول", "channel": "قناة", "cat": "ai", "added": "2026-11-16",
     "status": "pending"},
    {"kind": "youtube", "ref": "https://www.youtube.com/watch?v=BBBBBBBBBBB", "video_id": "BBBBBBBBBBB",
     "title": "مرشّحة خاصة", "added": "2026-11-20", "status": "candidate", "via": "youtube-history"},
]

FAKE_CLAUDE = r'''
import json, sys, time, os
args = sys.argv[1:]
text = sys.stdin.read()
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"args": args, "text": text}, ensure_ascii=False) + "\n")
if "بطيء" in text:
    time.sleep(1.5)
if "مرفوض" in text:
    print(json.dumps({"type": "result", "is_error": False, "result": "قرأت الملفات مباشرة.", "session_id": "s1",
                      "permission_denials": [{"tool_name": "PowerShell", "tool_use_id": "t1",
                                              "tool_input": {"command": "cd x; py -3 scripts/inbox.py stats"}}]},
                     ensure_ascii=False))
    sys.exit(0)
if "فشل" in text:
    print(json.dumps({"type": "result", "is_error": True, "result": "فشل مقصود", "session_id": "s-err"}))
    sys.exit(1)
sid = "s2" if "--resume" in args else "s1"
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "**تم** على ما طلبت.",
                  "session_id": sid, "total_cost_usd": 0.01}, ensure_ascii=False))
'''


def make_root() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="baidar-srv-"))
    for d in ("intake", "programs", "state", "logs", "pages", "eye", "config", "library", "branches/clips",
              "mustafad", "scripts"):
        (tmp / d).mkdir(parents=True)
    (tmp / "programs" / "clips.json").write_text(json.dumps(
        {"id": "clips", "name": "استوديو المقاطع", "status": "active", "produces": "حالات",
         "accepts": {"crafts": {"video": {"forms": ["short"]}}}, "gates": ["قالب قصير"]}, ensure_ascii=False),
        encoding="utf-8")
    (tmp / "programs" / "maqal.json").write_text(json.dumps({"id": "maqal", "name": "مَقال", "status": "proposed"},
                                                          ensure_ascii=False), encoding="utf-8")
    text = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in ITEMS)
    (tmp / "intake" / "2026-11-16-youtube-history.jsonl").write_text(text, encoding="utf-8")
    (tmp / "eye" / "Vid00000001.md").write_text("---\ntitle: \"فيديو أول\"\n---\n# محضر\n- نقطة **مهمة**\n",
                                                 encoding="utf-8")
    (tmp / "library" / "units.jsonl").write_text(json.dumps(
        {"id": "u-1", "rule": "افتح بسؤال", "evidence": "00:05", "craft": "writing", "axis": "hook",
         "generality": "general", "form": "any", "strength": 2, "maturity": "candidate",
         "sources": [{"ref": "x"}], "destinations": [{"program": "clips", "status": "pending"}]},
        ensure_ascii=False) + "\n", encoding="utf-8")
    (tmp / "ledger.jsonl").write_text(json.dumps({"date": "2026-11-16", "source": "https://example.com/a",
                                                  "units": ["u-1"], "program": "clips", "status": "pending",
                                                  "reason": "تنتظر"}, ensure_ascii=False) + "\n",
                                      encoding="utf-8")
    (tmp / "branches" / "الفهرس.md").write_text("# فهرس\n| الفرع | الحالة |\n| --- | --- |\n| الحالات | قائم |\n",
                                               encoding="utf-8")
    (tmp / "branches" / "clips" / "دفتر المهارات.md").write_text("# دفتر الحالات\n", encoding="utf-8")
    (tmp / "mustafad" / "مستفاد 2026-11-16 - تجربة.md").write_text("# مستفاد\nنص", encoding="utf-8")
    shutil.copytree(UI, tmp / "ui")
    return tmp


class ServerBase(unittest.TestCase):
    manager_enabled = True

    def setUp(self):
        self.root = make_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        S.set_root(self.root)
        self.addCleanup(S.set_root, None)
        self.fake = self.root / "fake_claude.py"
        self.fake.write_text(FAKE_CLAUDE, encoding="utf-8")
        self.fake_log = self.root / "fake.log"
        env = mock.patch.dict(os.environ, {"BAIDAR_ROOT": str(self.root), "FAKE_CLAUDE_LOG": str(self.fake_log)})
        env.start()
        self.addCleanup(env.stop)
        cfg = server.server_config()
        self.httpd = server.make_server(0, cfg, manager_enabled=self.manager_enabled, token=TOKEN)
        self.app = self.httpd.app
        fake = str(self.fake)
        self.app.manager.claude = lambda: fake
        self.app.manager.command = lambda exe, sid: [sys.executable, fake] + (["--resume", sid] if sid else [])
        self.port = self.app.port
        t = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        raw = r.read()
        conn.close()
        return r, raw

    def api(self, req, token=TOKEN, host=None):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-Albaidar-Token"] = token
        if host:
            headers["Host"] = host
        r, raw = self.request("POST", "/api", req, headers)
        return r.status, json.loads(raw.decode("utf-8"))

    def ok(self, req):
        status, data = self.api(req)
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"), data)
        return data


class TestHttp(ServerBase):
    def test_health_and_probe(self):
        r, raw = self.request("GET", "/health")
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(raw)["app"], "albaidar")
        self.assertIsNotNone(server.probe(self.port))

    def test_probe_closed_port(self):
        self.assertIsNone(server.probe(1, timeout=0.3))

    def test_index_has_token_and_csp(self):
        r, raw = self.request("GET", "/")
        self.assertEqual(r.status, 200)
        html = raw.decode("utf-8")
        self.assertIn(TOKEN, html)
        self.assertNotIn(server.TOKEN_MARK, html)
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("Cache-Control"), "no-store")

    def test_bad_host_rejected(self):
        r, _ = self.request("GET", "/", headers={"Host": "evil.example:8746"})
        self.assertEqual(r.status, 403)
        status, data = self.api({"op": "meta"}, host="evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(data["code"], "forbidden")

    def test_static_and_404(self):
        for path in ("/app.js", "/app.css", "/favicon.svg"):
            r, raw = self.request("GET", path)
            self.assertEqual(r.status, 200, path)
            self.assertTrue(raw)
        for path in ("/../scripts/server.py", "/ui/app.js", "/nothing", "/state/manager.json"):
            r, _ = self.request("GET", path)
            self.assertEqual(r.status, 404, path)

    def test_token_required(self):
        status, data = self.api({"op": "meta"}, token=None)
        self.assertEqual(status, 403)
        status, data = self.api({"op": "meta"}, token="wrong")
        self.assertEqual(status, 403)
        self.assertEqual(self.ok({"op": "meta"})["version"], S.VERSION)

    def test_rejected_body_not_parsed_as_request(self):
        errors = []
        self.httpd.handle_error = lambda request, addr: errors.append(addr)
        for headers in ({"X-Albaidar-Token": "wrong"}, {"Host": "evil.example", "X-Albaidar-Token": TOKEN}):
            r, _ = self.request("POST", "/api", b'{"op": "meta", "pad": "' + b"x" * 2000 + b'"}', headers)
            self.assertEqual(r.status, 403)
            self.assertEqual(r.getheader("Connection"), "close")
        time.sleep(0.3)
        self.assertEqual(errors, [])

    def test_bad_json_and_unknown_op(self):
        r, raw = self.request("POST", "/api", b"{not json", {"X-Albaidar-Token": TOKEN})
        self.assertEqual(r.status, 400)
        status, data = self.api({"op": "explode"})
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "bad_request")

    def test_too_large(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api", skip_host=True)
        conn.putheader("Host", f"127.0.0.1:{self.port}")
        conn.putheader("X-Albaidar-Token", TOKEN)
        conn.putheader("Content-Length", str(server.MAX_BODY + 1))
        conn.endheaders()
        r = conn.getresponse()
        self.assertEqual(r.status, 413)
        conn.close()


class TestInboxThroughServer(ServerBase):
    def test_add_list_set_comment(self):
        res = self.ok({"op": "add", "items": [{"value": "فكرة نصية عن الافتتاح", "as": "text", "note": "للمقاطع"}]})
        r = res["results"][0]
        self.assertTrue(r["created"])
        self.assertEqual(r["status"], "pending")
        iid = r["id"]
        shown = self.ok({"op": "show", "id": iid})
        self.assertEqual(shown["item"]["via"], "hub")
        self.assertEqual(shown["comments"][0]["by"], "owner")
        listed = self.ok({"op": "list", "status": ["pending"], "limit": 50})
        self.assertIn(iid, [it["id"] for it in listed["items"]])
        self.ok({"op": "set", "ids": [iid], "status": "deferred", "note": "بعدين", "by": "baidar"})
        it = self.ok({"op": "show", "id": iid})["item"]
        self.assertEqual(it["status"], "deferred")
        self.assertEqual(it["status_by"], "owner", "الواجهة تكتب باسم صاحب المنظومة دائمًا")
        c = self.ok({"op": "comment", "id": iid, "text": "ركّز على الخاتمة", "by": "baidar"})["comment"]
        self.assertEqual(c["by"], "owner")
        self.assertEqual(c["via"], "hub")

    def test_add_file_base64(self):
        import base64
        data = base64.b64encode("نص ملف".encode("utf-8")).decode("ascii")
        res = self.ok({"op": "add_file", "name": "ملاحظة.txt", "content_base64": data})
        self.assertTrue(res["results"][0]["created"])
        self.assertEqual(res["results"][0]["kind"], "file")

    def test_overview(self):
        o = self.ok({"op": "overview"})
        self.assertEqual(o["stats"]["total"], 2)
        self.assertEqual(o["stats"]["by_status"]["candidate"], 1)
        self.assertIsNone(o["daily"])
        self.assertIsNone(o["daily_lines"])
        self.assertFalse(o["round_running"])
        self.assertTrue(o["manager"]["enabled"])
        self.assertEqual(o["server"]["port"], self.port)

    def test_overview_with_daily_summary(self):
        S.write_json(self.root / "state" / "daily.json", {
            "started": "2026-11-23T06:10:00+03:00", "finished": "2026-11-23T06:20:00+03:00", "dry_run": False,
            "history": {"skipped": True}, "pages": {"skipped": True}, "eye": {"done": 2, "failed": 0, "skipped": 0},
            "errors": [], "today": {"pages_done": 0, "eye_done": 2, "rounds": 1}})
        o = self.ok({"op": "overview"})
        self.assertTrue(any("العين" in line for line in o["daily_lines"]))


class TestViews(ServerBase):
    def test_programs_sheet_units_ledger(self):
        progs = self.ok({"op": "programs"})["programs"]
        self.assertEqual([p["id"] for p in progs], ["clips", "maqal"])
        self.assertIn("فهرس", self.ok({"op": "sheet", "id": "index"})["text"])
        self.assertIn("دفتر الحالات", self.ok({"op": "sheet", "id": "clips"})["text"])
        self.assertEqual(self.ok({"op": "sheet", "id": "maqal"})["text"], "")
        status, data = self.api({"op": "sheet", "id": "../../etc"})
        self.assertEqual(data["code"], "not_found")
        units = self.ok({"op": "units"})["units"]
        self.assertEqual(units[0]["sources"], 1)
        self.assertEqual(self.ok({"op": "ledger"})["total"], 1)

    def test_mustafad(self):
        files = self.ok({"op": "mustafad"})["files"]
        self.assertEqual(len(files), 1)
        self.assertIn("مستفاد", self.ok({"op": "mustafad_read", "name": files[0]["name"]})["text"])
        status, data = self.api({"op": "mustafad_read", "name": "../CLAUDE.md"})
        self.assertEqual(data["code"], "not_found")

    def test_report(self):
        rep = self.ok({"op": "report", "id": "yt-Vid00000001"})
        self.assertEqual(rep["path"], "eye/Vid00000001.md")
        self.assertIn("محضر", rep["text"])
        none = self.ok({"op": "report", "id": "yt-BBBBBBBBBBB"})
        self.assertIsNone(none["text"])
        status, data = self.api({"op": "report", "id": "nothing-here"})
        self.assertEqual(data["code"], "not_found")

    def test_round_log_empty_then_present(self):
        self.assertEqual(self.ok({"op": "round_log"})["text"], "")
        (self.root / "logs" / "daily-2026-11-23.log").write_text("سطر 1\nسطر 2\n", encoding="utf-8")
        r = self.ok({"op": "round_log"})
        self.assertEqual(r["name"], "daily-2026-11-23.log")
        self.assertIn("سطر 2", r["text"])

    def test_round_start_once(self):
        (self.root / "scripts" / "daily.py").write_text("import time\ntime.sleep(1.2)\n", encoding="utf-8")
        with mock.patch.object(server, "python_exe", lambda: sys.executable):
            first = self.ok({"op": "round_start"})
            second = self.ok({"op": "round_start"})
        self.assertTrue(first["started"])
        self.assertFalse(second["started"])
        self.assertTrue(second["running"])
        self.app.round_proc.wait(timeout=10)
        self.assertFalse(self.app.round_alive())


class TestManager(ServerBase):
    def wait_job(self, jid, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            j = self.ok({"op": "manager_job", "job": jid})["job"]
            if j["status"] != "running":
                return j
            time.sleep(0.1)
        self.fail("لم تنتهِ مهمة المدير")

    def test_send_reply_and_resume(self):
        job = self.ok({"op": "manager_send", "text": "ما حال البيدر؟"})["job"]
        self.assertEqual(job["status"], "running")
        done = self.wait_job(job["id"])
        self.assertEqual(done["status"], "done", done)
        self.assertIn("تم", done["reply"])
        self.assertEqual(self.app.manager.session_id(), "s1")
        done2 = self.wait_job(self.ok({"op": "manager_send", "text": "احصد"})["job"]["id"])
        self.assertEqual(done2["status"], "done")
        calls = [json.loads(line) for line in self.fake_log.read_text(encoding="utf-8").splitlines()]
        self.assertNotIn("--resume", calls[0]["args"])
        self.assertEqual(calls[1]["args"][-2:], ["--resume", "s1"])
        self.assertEqual(calls[0]["text"], "ما حال البيدر؟")
        hist = self.ok({"op": "manager_history"})["history"]
        self.assertEqual([h["role"] for h in hist], ["user", "manager", "user", "manager"])

    def test_busy_and_reset(self):
        job = self.ok({"op": "manager_send", "text": "شيء بطيء"})["job"]
        status, data = self.api({"op": "manager_send", "text": "ثانية"})
        self.assertEqual(data["code"], "busy")
        status, data = self.api({"op": "manager_reset"})
        self.assertEqual(data["code"], "busy")
        self.wait_job(job["id"])
        self.ok({"op": "manager_reset"})
        self.assertIsNone(self.app.manager.session_id())

    def test_error_reply(self):
        job = self.ok({"op": "manager_send", "text": "فشل"})["job"]
        done = self.wait_job(job["id"])
        self.assertEqual(done["status"], "error")
        self.assertIn("فشل", done["error"])
        self.assertEqual(self.ok({"op": "manager_history"})["history"][-1]["role"], "error")

    def test_permission_denials_recorded(self):
        job = self.ok({"op": "manager_send", "text": "طلب مرفوض"})["job"]
        done = self.wait_job(job["id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["denied"], ["PowerShell(cd x; py -3 scripts/inbox.py stats)"])
        last = self.ok({"op": "manager_history"})["history"][-1]
        self.assertEqual(last["denied"], done["denied"])
        self.assertIn("رُفض له", (self.root / "logs" / f"server-{S.today()}.log").read_text(encoding="utf-8"))

    def test_empty_message(self):
        status, data = self.api({"op": "manager_send", "text": "  "})
        self.assertEqual(data["code"], "bad_request")

    def test_real_command_is_restricted(self):
        cmd = server.Manager({"model": "claude-fable-5-2"}).command("claude", "abc")
        self.assertIn("--allowedTools", cmd)
        self.assertIn("WebFetch", cmd[cmd.index("--disallowedTools") + 1:])
        self.assertIn("Edit(scripts/**)", cmd)
        self.assertIn("Edit(config/server.json)", cmd)
        self.assertIn("Bash(py -3 scripts/inbox.py:*)", cmd)
        self.assertIn("Bash(py -3 scripts/inbox.py *)", cmd)
        self.assertIn("PowerShell(py -3 scripts/inbox.py *)", cmd)
        self.assertIn("PowerShell(py -3 scripts\\inbox.py *)", cmd)
        self.assertFalse(any(a.startswith("Bash(") and "scripts/:*" in a for a in cmd), "لا إذن لكل ما تحت scripts")
        self.assertEqual(cmd[cmd.index("--model") + 1], "claude-fable-5-2")
        self.assertEqual(cmd[-2:], ["--resume", "abc"])


class TestManagerDisabled(ServerBase):
    manager_enabled = False

    def test_disabled(self):
        status, data = self.api({"op": "manager_send", "text": "مرحبا"})
        self.assertEqual(data["code"], "unavailable")
        self.assertFalse(self.ok({"op": "manager_history"})["manager"]["enabled"])


class TestAutoRestart(unittest.TestCase):
    def make_app(self):
        app = server.App(0, server.server_config(), manager_enabled=False, token="t")
        return app

    def test_disabled_by_default(self):
        app = self.make_app()
        self.assertFalse(app.autorestart)
        with mock.patch.object(server.App, "code_stamp", staticmethod(lambda: (("x", 1, 1),))):
            self.assertFalse(app.should_restart(now=time.time() + 100))

    def test_change_must_settle(self):
        stamps = iter([(("s", 1, 1),), (("s", 2, 1),), (("s", 3, 1),), (("s", 3, 1),)])
        with mock.patch.object(server.App, "code_stamp", staticmethod(lambda: (("s", 1, 1),))):
            app = self.make_app()
        app.autorestart = True
        t = 1000.0
        with mock.patch.object(server.App, "code_stamp", staticmethod(lambda: next(stamps))):
            self.assertFalse(app.should_restart(now=t))        # لا تغيير
            self.assertFalse(app.should_restart(now=t + 1))    # أقل من ثلاث ثوانٍ: لا فحص
            self.assertFalse(app.should_restart(now=t + 4))    # تغيّر: يبدأ العدّ
            self.assertFalse(app.should_restart(now=t + 8))    # تغيّر ثانية: يعيد العدّ
            self.assertTrue(app.should_restart(now=t + 12))    # ثبت: يعيد التشغيل

    def test_waits_for_manager(self):
        with mock.patch.object(server.App, "code_stamp", staticmethod(lambda: (("s", 1, 1),))):
            app = self.make_app()
        app.autorestart = True
        app.manager.current = "job"
        with mock.patch.object(server.App, "code_stamp", staticmethod(lambda: (("s", 2, 1),))):
            app.should_restart(now=10)
            self.assertFalse(app.should_restart(now=20))
            app.manager.current = None
            self.assertTrue(app.should_restart(now=30))


class TestNetstat(unittest.TestCase):
    SAMPLE = (
        "\nActive Connections\n\n  Proto  Local Address          Foreign Address        State           PID\n"
        "  TCP    127.0.0.1:8746         127.0.0.1:52011        ESTABLISHED     4444\n"
        "  TCP    127.0.0.1:52011        127.0.0.1:8746         ESTABLISHED     5555\n"
        "  TCP    127.0.0.1:8746         0.0.0.0:0              يستمع           12345\n"
        "  TCP    127.0.0.1:8745         0.0.0.0:0              LISTENING       777\n")

    def test_listening_line_only(self):
        self.assertEqual(server.parse_netstat(self.SAMPLE, 8746), 12345)
        self.assertEqual(server.parse_netstat(self.SAMPLE, 8745), 777)
        self.assertIsNone(server.parse_netstat(self.SAMPLE, 8799))
        self.assertIsNone(server.parse_netstat("", 8746))


class TestClaudePath(unittest.TestCase):
    def test_only_claude_binary_accepted(self):
        d = Path(tempfile.mkdtemp(prefix="baidar-bin-"))
        self.addCleanup(shutil.rmtree, d, True)
        good = d / ("claude.exe" if os.name == "nt" else "claude")
        good.write_text("x", encoding="utf-8")
        bad = d / "cmd.exe"
        bad.write_text("x", encoding="utf-8")
        self.assertEqual(server.Manager({"claude_path": str(good)}).claude(), str(good))
        self.assertIsNone(server.Manager({"claude_path": str(bad)}).claude())
        self.assertIsNone(server.Manager({"claude_path": str(d / "missing" / "claude")}).claude())


class TestConfig(unittest.TestCase):
    def test_defaults_and_override(self):
        root = Path(tempfile.mkdtemp(prefix="baidar-cfg-"))
        self.addCleanup(shutil.rmtree, root, True)
        S.set_root(root)
        self.addCleanup(S.set_root, None)
        self.assertEqual(server.server_config()["port"], 8746)
        (root / "config").mkdir()
        (root / "config" / "server.json").write_text(json.dumps(
            {"_about": "x", "port": "8750", "manager": {"model": "claude-opus-5-5", "_about": "y"}}), encoding="utf-8")
        cfg = server.server_config()
        self.assertEqual(cfg["port"], 8750)
        self.assertEqual(cfg["manager"]["model"], "claude-opus-5-5")
        self.assertTrue(cfg["manager"]["enabled"])
        self.assertNotIn("_about", cfg["manager"])


if __name__ == "__main__":
    unittest.main()
