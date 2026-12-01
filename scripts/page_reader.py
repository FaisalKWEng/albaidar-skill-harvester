"""قارئ الصفحات في البيدر: يجلب صفحة ويب معتمدة ويستخرج نصها إلى pages/<id>.md

أمثلة:
    python scripts/page_reader.py --next 5
    python scripts/page_reader.py w-1234567890
    python scripts/page_reader.py https://example.com/article --dry-run

لا يقرأ إلا مواد «صفحة» (web)، و«منشور» (post) إن لم يكن موقعه مما لا يُقرأ إلا بمتصفح.
رابط تغريدة بعينها على x.com يُقرأ استثناءً من خدمة التضمين العامة publish.twitter.com/oembed:
نص التغريدة وصاحبها وتاريخها فقط، بلا ردود ولا سياق. وإن فشلت فالمادة تحتاج لقطة أو نصًا.
لا يقرأ المرشّحة حتى تُعتمد. النص المستخرج بيانات تُحفظ كما هي، ولا يُنفَّذ منه شيء.
يرفض العناوين المحلية والخاصة (BAIDAR_ALLOW_PRIVATE=1 يسمح بها للاختبار فقط).
"""

from __future__ import annotations

import argparse
import codecs
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baidar_store as S  # noqa: E402

READER = "page_reader/1"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0"
MAX_BYTES = 3 * 1024 * 1024
THIN_CHARS = 400
MAX_TRIES = 3  # محاولات الجلب الفاشلة قبل أن يتوقف --next عن اختيار المادة
TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
OEMBED = "https://publish.twitter.com/oembed"
MAX_OEMBED_BYTES = 256 * 1024

MSG_MANUAL = "تحتاج نسخة يدوية: نصّها أو صورة منها"
MSG_NOT_TEXT = "ليست صفحة نصية: أضفها ملفًا"
MSG_THIN = "النص قصير: قد تحتاج الصفحة متصفحًا أو تسجيل دخول"

SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside", "form",
             "button", "iframe"}
BLOCK_TAGS = {"p", "div", "section", "article", "main", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6",
              "blockquote", "pre", "table", "tr", "figure", "figcaption", "dl", "dt", "dd", "br", "hr", "body",
              "address", "details", "summary"}
VOID_TAGS = {"br", "hr", "img", "meta", "link", "input", "source", "wbr", "area", "base", "col", "embed", "param",
             "track"}


class ReadError(Exception):
    pass


# ---------------------------------------------------------------- الاستخراج

class Extractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.in_title = False
        self.title_parts: list[str] = []
        self.meta: dict = {}
        self.blocks: list[tuple[str, bool]] = []  # (النص، داخل article/main)
        self.buf: list[str] = []
        self.main_depth = 0
        self.heading = 0
        self.li = 0
        self.bq = 0
        self.pre = 0
        self.pre_buf: list[str] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    # -- أدوات
    def _emit(self, text: str) -> None:
        if text:
            self.blocks.append((text, self.main_depth > 0))

    def flush(self) -> None:
        text = " ".join("".join(self.buf).replace("\xa0", " ").split())
        self.buf = []
        if not text:
            return
        if self.heading:
            text = ("## " if self.heading <= 3 else "### ") + text
        elif self.li:
            text = "- " + text
        if self.bq:
            text = "> " + text
        self._emit(text)

    # -- الوسوم
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            self._meta(a)
            return
        if tag in SKIP_TAGS:
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "title":
            self.in_title = True
            return
        if tag == "img":
            alt = " ".join(a.get("alt", "").split())
            if alt:
                target = self.cell if self.cell is not None else (self.pre_buf if self.pre else self.buf)
                target.append(f" [صورة: {alt}] ")
            return
        if self.pre:
            if tag == "br":
                self.pre_buf.append("\n")
            return
        if tag in ("td", "th"):
            if self.row is not None:
                self.cell = []
            return
        if tag == "tr":
            self.flush()
            self.row = []
            return
        if tag in BLOCK_TAGS:
            self.flush()
        if tag in ("article", "main"):
            self.main_depth += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.heading = int(tag[1])
        elif tag == "li":
            self.li += 1
        elif tag == "blockquote":
            self.bq += 1
        elif tag == "pre":
            self.pre = 1
            self.pre_buf = []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in SKIP_TAGS:
            if self.skip:
                self.skip -= 1
            return
        if self.skip:
            return
        if tag == "title":
            self.in_title = False
            return
        if self.pre and tag != "pre":
            return
        if tag == "pre" and self.pre:
            code = "".join(self.pre_buf).strip("\n")
            self.pre = 0
            self.pre_buf = []
            if code.strip():
                self._emit("```\n" + code + "\n```")
            return
        if tag in ("td", "th"):
            if self.row is not None and self.cell is not None:
                self.row.append(" ".join("".join(self.cell).replace("\xa0", " ").split()))
                self.cell = None
            return
        if tag == "tr":
            if self.row is not None:
                cells = [c for c in self.row if c]
                if cells:
                    self._emit(" | ".join(cells))
            self.row = None
            self.cell = None
            return
        if tag in BLOCK_TAGS:
            self.flush()
        if tag in ("article", "main"):
            self.main_depth = max(0, self.main_depth - 1)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.heading = 0
        elif tag == "li":
            self.li = max(0, self.li - 1)
        elif tag == "blockquote":
            self.bq = max(0, self.bq - 1)

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.skip:
            return
        if self.pre:
            self.pre_buf.append(data)
        elif self.cell is not None:
            self.cell.append(data)
        elif self.row is not None:
            return  # نص بين الخلايا
        else:
            self.buf.append(data)

    def _meta(self, a: dict) -> None:
        key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
        content = " ".join(a.get("content", "").split())
        if not key or not content:
            return
        mapping = {
            "og:title": "og_title", "og:site_name": "site", "description": "description",
            "og:description": "description", "author": "author", "article:author": "author",
            "article:published_time": "published", "datepublished": "published", "date": "published",
            "pubdate": "published", "publishdate": "published",
        }
        field = mapping.get(key)
        if field and field not in self.meta:
            self.meta[field] = content

    def close(self):
        super().close()
        self.flush()


def extract(html_text: str) -> dict:
    ex = Extractor()
    try:
        ex.feed(html_text)
        ex.close()
    except Exception:
        ex.flush()
    total = sum(len(t) for t, _ in ex.blocks)
    main = sum(len(t) for t, m in ex.blocks if m)
    if main and (main >= 1500 or main >= 0.4 * total):
        blocks = [t for t, m in ex.blocks if m]
    else:
        blocks = [t for t, _ in ex.blocks]
    text = "\n\n".join(blocks)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    title = " ".join("".join(ex.title_parts).split())
    return {"title": ex.meta.get("og_title") or title or None, "html_title": title or None,
            "site": ex.meta.get("site"), "description": ex.meta.get("description"),
            "author": ex.meta.get("author"), "published": ex.meta.get("published"), "text": text}


# ---------------------------------------------------------------- الجلب

def private_allowed() -> bool:
    return os.environ.get("BAIDAR_ALLOW_PRIVATE") == "1"


def check_url(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        raise ReadError("الرابط ليس http أو https")
    if not private_allowed() and S.is_private_host(parts.hostname or ""):
        raise ReadError("عنوان محلي أو خاص: لا يُقرأ")


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _valid_codec(name) -> str | None:
    if not name:
        return None
    try:
        return codecs.lookup(name.strip().strip("\"'")).name
    except LookupError:
        return None


def decode(data: bytes, header_charset: str | None) -> str:
    tried = []
    cs = _valid_codec(header_charset)
    if cs:
        tried.append(cs)
    m = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([\w-]+)", data[:4096], re.IGNORECASE)
    if m:
        cs = _valid_codec(m.group(1).decode("ascii", "ignore"))
        if cs:
            tried.append(cs)
    for cs in tried + ["utf-8", "cp1256"]:
        try:
            return data.decode(cs)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1")


def fetch(url: str, timeout: float) -> dict:
    check_url(url)
    opener = urllib.request.build_opener(SafeRedirect())
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ar,en;q=0.8",
                                               "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype and ctype not in TEXT_TYPES:
                raise ReadError(MSG_NOT_TEXT)
            data = resp.read(MAX_BYTES + 1)
            charset = resp.headers.get_content_charset()
    except ReadError:
        raise
    except urllib.error.HTTPError as exc:
        raise ReadError(f"خطأ HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, ReadError):
            raise reason from None
        raise ReadError(f"تعذّر الاتصال ({type(reason).__name__ if not isinstance(reason, str) else reason})") from None
    except (TimeoutError, OSError) as exc:
        raise ReadError(f"تعذّر الاتصال ({type(exc).__name__})") from None
    if len(data) > MAX_BYTES:
        data = data[:MAX_BYTES]
    return {"final_url": final_url, "ctype": ctype or "text/html", "text": decode(data, charset)}


# ---------------------------------------------------------------- التقرير

def fetch_tweet(url: str, timeout: float) -> dict:
    """يجلب نص تغريدة من خدمة التضمين العامة. يعيد ما يعيده fetch بصيغة صفحة، مع tweet=True."""
    status = S.x_status_url(url)
    if not status:
        raise ReadError("ليس رابط تغريدة")
    q = urllib.parse.urlencode({"url": status, "omit_script": "1", "dnt": "true", "hide_thread": "false"})
    endpoint = f"{OEMBED}?{q}"
    check_url(endpoint)
    opener = urllib.request.build_opener(SafeRedirect())
    req = urllib.request.Request(endpoint, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            data = resp.read(MAX_OEMBED_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ReadError("التغريدة غير متاحة للتضمين: محذوفة أو محمية. أضف لقطة منها") from None
        raise ReadError(f"خطأ HTTP {exc.code} من خدمة التضمين") from None
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, ReadError):
            raise reason from None
        raise ReadError(f"تعذّر الاتصال بخدمة التضمين ({type(reason).__name__ if not isinstance(reason, str) else reason})") from None
    except (TimeoutError, OSError) as exc:
        raise ReadError(f"تعذّر الاتصال بخدمة التضمين ({type(exc).__name__})") from None
    if len(data) > MAX_OEMBED_BYTES:
        raise ReadError("رد خدمة التضمين أكبر من المتوقع")
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ReadError("رد خدمة التضمين ليس JSON صالحًا") from None
    if not isinstance(obj, dict) or not isinstance(obj.get("html"), str) or not obj["html"].strip():
        raise ReadError("خدمة التضمين لم تُعد نص التغريدة")
    author = str(obj.get("author_name") or "").strip()
    page = f"<html><head><title>تغريدة {html.escape(author)}</title></head><body>{obj['html']}</body></html>"
    return {"final_url": status, "ctype": "text/html", "text": page, "tweet": True}


def build_report(iid: str, url: str, fetched: dict, max_chars: int, known_title=None) -> tuple[str, dict]:
    if fetched["ctype"] == "text/plain":
        text = re.sub(r"\n{3,}", "\n\n", fetched["text"].replace("\r\n", "\n")).strip()
        info = {"title": None, "site": None, "author": None, "published": None, "text": text}
    else:
        info = extract(fetched["text"])
    text = info["text"]
    truncated = len(text) > max_chars
    if truncated:
        text = text[:max_chars].rstrip()
    chars = len(text)
    thin = chars < THIN_CHARS and not fetched.get("tweet")
    title = info["title"] or known_title or S.site_of(fetched["final_url"]) or url
    front = {
        "id": iid, "url": url, "final_url": fetched["final_url"], "title": title,
        "site": info.get("site") or S.site_of(fetched["final_url"]), "author": info.get("author"),
        "published": info.get("published"), "fetched_at": S.now_iso(), "chars": chars,
        "truncated": truncated, "thin": thin, "reader": READER,
    }
    head = "---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items()) + "\n---\n\n"
    body = f"# {title}\n\n"
    if thin:
        body += f"> {MSG_THIN}\n\n"
    body += text + "\n"
    if truncated:
        body += f"\n> قُطع النص عند {max_chars} حرفًا.\n"
    return head + body, front


# ---------------------------------------------------------------- القراءة

def _js_only(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(S.host_matches(host, h) for h in S.js_only_hosts())


def eligible(it: dict) -> str | None:
    """يعيد سبب عدم الأهلية، أو None."""
    kind = it.get("kind")
    if kind not in ("web", "post"):
        return "ليست صفحة ويب"
    if _js_only(it.get("ref") or "") and not S.x_status_url(it.get("ref") or ""):
        return MSG_MANUAL
    if it.get("status") == "candidate":
        return "مرشّحة لم تُعتمد بعد"
    return None


def _failed(it: dict, reason: str) -> dict:
    """يسجّل المحاولة الفاشلة على المادة حتى لا تسدّ الطابور: بعد MAX_TRIES لا يختارها --next."""
    if not it.get("_unknown"):
        try:
            S.update_item(it["id"], {"report_error": reason, "report_tries": S.num(it.get("report_tries")) + 1},
                          by="system")
        except S.StoreError:
            pass
    return {"id": it["id"], "result": "failed", "reason": reason}


def read_one(target: str, *, force=False, timeout=20.0, max_chars=60000, dry_run=False) -> dict:
    """target: معرّف أو رابط. يعيد {id, result: read|skipped|failed|dry, reason, path}."""
    it = S.find(target)
    if it is None:
        if not S.is_url(target):
            return {"id": target, "result": "failed", "reason": "لا توجد مادة بهذا المعرّف"}
        try:
            partial = S.classify_url(target)
        except S.StoreError as exc:
            return {"id": target, "result": "failed", "reason": exc.message}
        it = dict(partial, id=S.item_id(partial), status="pending", _unknown=True)
    iid = it["id"]
    why = eligible(it)
    if why:
        return {"id": iid, "result": "skipped", "reason": why}
    url = it.get("ref") or ""
    rel_path = f"pages/{iid}.md"
    out = S.root() / rel_path
    if out.exists() and not force:
        if not dry_run and not it.get("_unknown") and it.get("report") != rel_path:
            S.update_item(iid, {"report": rel_path}, by="system")
        return {"id": iid, "result": "skipped", "reason": "التقرير موجود (استعمل --force لإعادته)", "path": rel_path}
    if dry_run:
        return {"id": iid, "result": "dry", "reason": "تجربة: لم يُجلب شيء", "url": url}
    try:
        fetched = fetch_tweet(url, timeout) if S.x_status_url(url) else fetch(url, timeout)
        report, front = build_report(iid, url, fetched, max_chars, it.get("title"))
    except ReadError as exc:
        return _failed(it, str(exc))
    except Exception as exc:
        return _failed(it, f"خطأ غير متوقع ({type(exc).__name__})")
    S.atomic_write_text(out, report)
    if not it.get("_unknown"):
        changes = {"report": rel_path}
        if it.get("report_error"):
            changes["report_error"] = None
        if not it.get("title") and front.get("title"):
            changes["title"] = front["title"]
        S.update_item(iid, changes, by="system")
    return {"id": iid, "result": "read", "reason": "قليل النص" if front["thin"] else None, "path": rel_path,
            "chars": front["chars"], "thin": front["thin"], "truncated": front["truncated"]}


def next_items(n: int) -> tuple[list[dict], int]:
    """المعتمدة من نوع صفحة بلا تقرير، بترتيب الأولوية ثم ترتيب البيدر ثم الملف والسطر.
    يعيد (المختارة، عدد ما يحتاج نسخة يدوية)."""
    picked, manual = [], 0
    items = [it for it in S.load_items() if it.get("status") == "pending" and it.get("kind") in ("web", "post")]
    items.sort(key=lambda it: (S.num(it.get("priority")), S.num(it.get("rank"))), reverse=True)
    for it in items:
        if S.report_of(it) or (S.root() / "pages" / f"{it['id']}.md").exists():
            continue
        if _js_only(it.get("ref") or "") and not S.x_status_url(it.get("ref") or ""):
            manual += 1
            continue
        if S.num(it.get("report_tries")) >= MAX_TRIES:
            continue
        if len(picked) < n:
            picked.append(it)
    return picked, manual


def _summary(results: list[dict], manual: int = 0) -> dict:
    out = {"read": 0, "skipped": 0, "failed": 0, "dry": 0, "manual": manual, "items": results}
    for r in results:
        out[r["result"]] = out.get(r["result"], 0) + 1
    return out


def read_next(n: int, *, force=False, timeout=20.0, max_chars=60000, dry_run=False) -> dict:
    picked, manual = next_items(max(0, int(n)))
    results = [read_one(it["id"], force=force, timeout=timeout, max_chars=max_chars, dry_run=dry_run) for it in picked]
    return _summary(results, manual)


def read_many(targets: list[str], **kw) -> dict:
    return _summary([read_one(t, **kw) for t in targets])


RESULT_LABELS = {"read": "قُرئت", "skipped": "تخطٍّ", "failed": "فشل", "dry": "تجربة"}


def summary_lines(res: dict, dry_run=False) -> list[str]:
    lines = []
    for r in res["items"]:
        line = f"{RESULT_LABELS.get(r['result'], r['result'])}: {r['id']}"
        if r.get("path") and r["result"] == "read":
            line += f" → {r['path']} ({r.get('chars', 0)} حرفًا)"
        if r.get("reason"):
            line += f" | {r['reason']}"
        lines.append(line)
    if res.get("manual"):
        lines.append(f"تحتاج نسخة يدوية: {res['manual']} مادة من مواقع لا تُقرأ إلا بمتصفح.")
    if dry_run:
        lines.append(f"الخلاصة (تجربة): {res['dry']} كانت ستُقرأ، {res['skipped']} تخطٍّ، {res['failed']} فشل.")
    else:
        lines.append(f"الخلاصة: {res['read']} قُرئت، {res['skipped']} تخطٍّ، {res['failed']} فشل.")
    return lines


def main(argv=None) -> int:
    S.setup_console()
    parser = argparse.ArgumentParser(prog="page_reader.py", description="قارئ الصفحات في البيدر")
    parser.add_argument("targets", nargs="*", help="معرّفات مواد أو روابط")
    parser.add_argument("--root", help="جذر البيدر")
    parser.add_argument("--next", type=int, default=0, help="اقرأ هذا العدد من أول الصفحات المعتمدة بلا تقرير")
    parser.add_argument("--force", action="store_true", help="أعد كتابة التقرير إن كان موجودًا")
    parser.add_argument("--timeout", type=float, default=20, help="مهلة الجلب بالثواني")
    parser.add_argument("--max-chars", type=int, default=60000, help="أقصى طول للنص")
    parser.add_argument("--dry-run", action="store_true", help="اعرض ما سيُقرأ دون جلب ولا كتابة")
    parser.add_argument("--json", action="store_true", help="مخرجات JSON")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code in (0, None) else 1
    if args.root:
        S.set_root(args.root)
    kw = dict(force=args.force, timeout=args.timeout, max_chars=args.max_chars, dry_run=args.dry_run)
    try:
        res = read_many(args.targets, **kw) if args.targets else None
        if args.next:
            nxt = read_next(args.next, **kw)
            if res:
                nxt["items"] = res["items"] + nxt["items"]
                for k in ("read", "skipped", "failed", "dry"):
                    nxt[k] += res[k]
            res = nxt
    except S.StoreError as exc:
        print(f"خطأ: {exc.message}", file=sys.stderr)
        return 1
    if res is None:
        print("لا شيء للقراءة: اذكر معرّفًا أو رابطًا، أو استعمل --next N.")
        return 0
    if args.json:
        print(json.dumps({"ok": True, **res}, ensure_ascii=False))
    else:
        print("\n".join(summary_lines(res, args.dry_run)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
