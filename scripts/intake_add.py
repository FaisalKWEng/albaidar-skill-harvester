"""إضافة روابط إلى وارد البيدر — غلاف توافق قديم حول «باب البيدر» (inbox.py).

أمثلة:
    python scripts/intake_add.py https://www.youtube.com/watch?v=Vid00000001
    python scripts/intake_add.py https://youtube.com/shorts/Short000001 --cat health

يعادل: python scripts/inbox.py add <الروابط> --fetch --via manual [--cat ...] [--origin ...]
فالتنفيذ واحد: المادة تُكتب في intake/<تاريخ اليوم>-inbox.jsonl «معتمدة تنتظر»، ويُجلب عنوانها
(وقناتها لليوتيوب) من الشبكة بمهلة قصيرة، وما كان موجودًا من قبل لا يتكرر.
يقبل روابط يوتيوب وغيرها من الروابط، ومعرّفات يوتيوب من 11 حرفًا (تُمرَّر مع --as youtube)، ويتخطى ما ليس رابطًا.
لإضافة ملفات أو نصوص أو التحكم في المواد استعمل inbox.py مباشرة.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402
import inbox  # noqa: E402


def main(argv=None) -> int:
    S.setup_console()
    parser = argparse.ArgumentParser(description="أضف روابط إلى وارد البيدر (غلاف inbox.py add)")
    parser.add_argument("links", nargs="+", help="روابط، أو معرّفات يوتيوب من 11 حرفًا")
    parser.add_argument("--cat", choices=S.CATS, default=None, help="فئة المادة")
    parser.add_argument("--origin", default="إضافة يدوية", help="من أين جاءت المادة")
    parser.add_argument("--root", help="جذر البيدر")
    args = parser.parse_args(argv)

    links, bare_ids = [], []
    for raw in args.links:
        raw = raw.strip()
        if re.fullmatch(r"[\w-]{11}", raw, re.ASCII):
            bare_ids.append(raw)  # معرّف يوتيوب مجرّد: يُمرَّر مع --as youtube كما كان يُقبل قديمًا
            continue
        try:
            kind = S.classify(raw).get("kind")
        except S.StoreError:
            kind = None
        if kind in ("youtube", "web", "post"):
            links.append(raw)
        else:
            print(f"تخطٍّ: لم أتعرف على رابط في «{raw}»", file=sys.stderr)
    if not links and not bare_ids:
        print("الخلاصة: أُضيف 0.")
        return 1
    common = ["--fetch", "--via", "manual", "--origin", args.origin] + (["--cat", args.cat] if args.cat else [])
    prefix = ["--root", args.root] if args.root else []
    code = 0
    if links:
        code = max(code, inbox.main(prefix + ["add", *links] + common))
    if bare_ids:
        code = max(code, inbox.main(prefix + ["add", *bare_ids, "--as", "youtube"] + common))
    return code


if __name__ == "__main__":
    sys.exit(main())
