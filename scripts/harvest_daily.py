"""الحصاد اليومي المحلي في البيدر: يطلب من مدير البيدر حصاد ما له تقرير، في حدود اليوم.

أمثلة:
    python scripts/harvest_daily.py
    python scripts/harvest_daily.py --dry-run
    python scripts/harvest_daily.py --batch 3

يعمل على الجهاز نفسه بعد الجولة المحلية: بجدولة يومية، أو بنقرة مزدوجة على run-harvest.bat.
يكلّم خادم الواجهة (scripts/server.py) كما تكلّمه الصفحة، فالمدير واحد ورسالة واحدة في كل وقت،
وكل ما يُطلب وما يُرد يظهر في شاشة «مدير البيدر». إن لم يكن الخادم يعمل فشغّله أولًا (run-ui-hidden.vbs).

الحد من harvest_per_day في config/daily.json، ويُحسب بما حُصد اليوم فعلًا في الصندوق، فتشغيله مرتين
في يوم لا يضاعف الحصاد. كل رسالة تطلب دفعة صغيرة حتى لا تتجاوز مهلة المدير، وأول رسالة تبدأ محادثة جديدة.
الملخص في state/harvest.json.
رمز الخروج 1 إن تعذّر الوصول إلى الخادم أو المدير، أو كان حصاد آخر يعمل الآن.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import baidar_store as S  # noqa: E402
import inbox  # noqa: E402

TOKEN_RE = re.compile(r'<meta name="albaidar-token" content="([^"]+)"')
DEFAULT_PORT = 8746
DEFAULT_BATCH = 4
MAX_BATCHES = 8
POLL_SECONDS = 5
LOCK_STALE = 3 * 3600
ROUND_RUNNING = "الجولة المحلية تعمل الآن"
CAP_REACHED = "بلغ حد الحصاد اليومي"
NOTHING_READY = "لا مادة لها تقرير"

MESSAGE = (
    "[الحصاد اليومي المجدول] احصد {n} من المواد المعتمدة التي لها تقرير، واعمل بتعليقات صاحب المنظومة عليها، "
    "ثم وزّع وابنِ الدفاتر. هذه رسالة من جدولة الجهاز، وصاحب المنظومة غير حاضر: لا تسأله، "
    "وما يحتاج قراره اكتبه في آخر ردك. اختم بخلاصة في سطور: ما حُصد بعناوينه، وكم وحدة جديدة، وما رُفض وسببه."
)


def server_settings() -> tuple[int, float]:
    """(منفذ خادم الواجهة، مهلة انتظار المدير بالثواني)."""
    cfg = S.read_json(S.root() / "config" / "server.json", {}) or {}
    manager = cfg.get("manager") if isinstance(cfg.get("manager"), dict) else {}
    try:
        port = int(cfg.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    try:
        minutes = float(manager.get("timeout_minutes") or 20)
    except (TypeError, ValueError):
        minutes = 20.0
    return port, max(60.0, minutes * 60) + 120


def counts() -> tuple[int, int]:
    """(جاهزة للحصاد الآن، حُصدت اليوم)."""
    today = S.today()
    done = sum(1 for it in S.load_items()
               if it.get("status") == "harvested" and str(it.get("status_at") or "").startswith(today))
    return int(inbox.stats()["ready"]), done


def fetch_token(base: str) -> str:
    with urllib.request.urlopen(base + "/", timeout=10) as resp:
        html = resp.read(400_000).decode("utf-8", errors="replace")
    found = TOKEN_RE.search(html)
    if not found:
        raise RuntimeError("صفحة البيدر لم تُرجع رمزها.")
    return found.group(1)


def api(base: str, token: str, req: dict, timeout: float = 30) -> dict:
    request = urllib.request.Request(
        base + "/api", data=json.dumps(req, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Albaidar-Token": token}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            data = json.loads(exc.read().decode("utf-8"))
        except ValueError:
            data = {"ok": False, "error": f"الخادم ردّ بالرمز {exc.code}."}
    if not isinstance(data, dict) or not data.get("ok"):
        raise RuntimeError(str((data or {}).get("error") or "ردّ غير مفهوم من خادم الواجهة."))
    return data


def ask_manager(base: str, token: str, text: str, new: bool, timeout: float) -> dict:
    job = api(base, token, {"op": "manager_send", "text": text, "new": bool(new)}).get("job") or {}
    deadline = time.monotonic() + timeout
    while job.get("status") == "running":
        if time.monotonic() > deadline:
            raise RuntimeError("تجاوز المدير مهلة الانتظار.")
        time.sleep(POLL_SECONDS)
        job = api(base, token, {"op": "manager_job", "job": job.get("id")}).get("job") or {}
    if job.get("status") != "done":
        raise RuntimeError(str(job.get("error") or "خطأ من مدير البيدر."))
    return job


def run(args) -> dict:
    cap = max(0, S.num(S.daily_config().get("harvest_per_day")))
    ready, done = counts()
    out = {"started": S.now_iso(), "finished": None, "dry_run": bool(args.dry_run), "cap": cap,
           "ready_before": ready, "harvested_today_before": done, "batches": [], "skipped": None, "error": None}
    left = cap - done
    if inbox.daily_status().get("running"):
        out["skipped"] = ROUND_RUNNING
    elif left <= 0:
        out["skipped"] = CAP_REACHED
    elif ready <= 0:
        out["skipped"] = NOTHING_READY
    elif args.dry_run:
        out["planned"] = min(ready, left)
    else:
        port, timeout = server_settings()
        base = f"http://127.0.0.1:{port}"
        try:
            token = fetch_token(base)
            while left > 0 and ready > 0 and len(out["batches"]) < MAX_BATCHES:
                n = min(max(1, args.batch), left, ready)
                job = ask_manager(base, token, MESSAGE.format(n=n), new=not out["batches"], timeout=timeout)
                ready_now, done_now = counts()
                gained = max(0, done_now - done)
                out["batches"].append({"asked": n, "harvested": gained, "ms": job.get("ms"),
                                       "reply_tail": str(job.get("reply") or "")[-800:]})
                if gained == 0 and ready_now >= ready:
                    break  # لا تقدّم: لا تُكرَّر الرسالة نفسها
                left -= gained
                ready, done = ready_now, done_now
        except urllib.error.URLError as exc:
            out["error"] = f"خادم الواجهة لا يعمل على المنفذ {port} ({exc.reason}). شغّل run-ui-hidden.vbs ثم أعد."
        except (RuntimeError, OSError, ValueError) as exc:
            out["error"] = str(exc)[:600] or type(exc).__name__
    ready, done = counts()
    out.update(ready_after=ready, harvested_today=done, finished=S.now_iso())
    if not args.dry_run:
        try:
            S.write_json(S.root() / "state" / "harvest.json", out)
        except Exception as exc:
            out["error"] = out["error"] or f"تعذّرت كتابة state/harvest.json: {exc}"
    return out


def summary_lines(out: dict) -> list[str]:
    gained = sum(b["harvested"] for b in out["batches"])
    lines = [f"الحصاد اليومي{' (تجربة)' if out['dry_run'] else ''}: حُصد {gained} في {len(out['batches'])} رسالة. "
             f"حصيلة اليوم {out['harvested_today']} من {out['cap']}، وبقي {out['ready_after']} مادة لها تقرير."]
    if out.get("skipped"):
        lines.append(f"لم يُطلب شيء: {out['skipped']}.")
    if "planned" in out:
        lines.append(f"كان سيُطلب حصاد {out['planned']} مادة.")
    if out.get("error"):
        lines.append(f"خطأ: {out['error']}")
    return lines


def main(argv=None) -> int:
    S.setup_console()
    parser = argparse.ArgumentParser(prog="harvest_daily.py", description="الحصاد اليومي المحلي في البيدر")
    parser.add_argument("--root", help="جذر البيدر")
    parser.add_argument("--batch", type=int, default=DEFAULT_BATCH, help="عدد المواد في كل رسالة إلى المدير")
    parser.add_argument("--dry-run", action="store_true", help="تجربة: لا يُكلَّم المدير ولا يُكتب ملخص")
    parser.add_argument("--json", action="store_true", help="مخرجات JSON")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 1
    if args.root:
        S.set_root(args.root)
    lock = S.FileLock(S.root() / "state" / "harvest-lock.json", LOCK_STALE, 0)
    try:
        lock.acquire(wait=0)
    except S.StoreError as exc:
        msg = "حصاد آخر يعمل الآن" if exc.code == "locked" else exc.message
        print(json.dumps({"ok": False, "code": exc.code, "error": msg}, ensure_ascii=False) if args.json
              else f"{msg}. لم يبدأ هذا الحصاد.", file=sys.stdout if args.json else sys.stderr)
        return 1
    try:
        out = run(args)
    finally:
        lock.release()
    print(json.dumps({"ok": not out["error"], **out}, ensure_ascii=False) if args.json
          else "\n".join(summary_lines(out)))
    return 1 if out["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
