"""اختبارات ساعي الحصاد (distribute.py). تعمل على مجلدات مؤقتة فقط."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import distribute as D  # noqa: E402

CARDS = {
    "clips": {"id": "clips", "name": "استوديو المقاطع", "status": "active",
              "accepts": {"crafts": {"video": {"forms": ["short"]}, "writing": {"forms": ["short"]},
                                     "image": {},
                                     "publishing": {"axes": ["post", "publishing"], "forms": ["short"]}},
                          "domains": ["story", "heritage"]},
              "inbox": "outbox/clips/", "format": "units-json"},
    "studio": {"id": "studio", "name": "استوديو الفيديو", "status": "active",
               "accepts": {"crafts": ["video", "writing"], "domains": ["health"]},
               "inbox": "outbox/studio/", "format": "harvest_packet"},
    "poster": {"id": "poster", "name": "ناشر", "status": "pending_definition",
               "accepts": {"crafts": ["publishing"], "axes": ["publishing", "packaging", "post"]},
               "inbox": None, "format": "units-json"},
    "sard": {"id": "sard", "name": "السرد", "status": "proposed",
             "accepts": {"crafts": {"writing": {}}}},
    "claude-project": {"id": "claude-project", "name": "مشروع", "status": "active",
                       "accepts": {"layers": ["knowledge"]}, "inbox": "mustafad/", "format": "mustafad-md"},
}


def unit(n, craft, axis, gen="general", form=None, strength=2, maturity="repeated", dests=None, rule=None):
    u = {"id": f"u-2026-11-16-{n}", "rule": rule or f"قاعدة {craft} {axis} رقم {chr(0x0627 + int(n))}.",
         "evidence": "شاهد", "craft": craft, "axis": axis, "generality": gen,
         "strength": strength, "maturity": maturity,
         "sources": [{"ref": f"https://example.com/{n}", "evidence": "…", "date": "2026-11-16"}],
         "destinations": dests or []}
    if form is not None:
        u["form"] = form
    return u


UNITS = [
    unit("01", "video", "pacing", form="any"),
    unit("02", "video", "hook", form="long"),
    unit("03", "writing", "structure", gen="topic:health", form="short"),
    unit("04", "writing", "tone", gen="topic:story"),
    unit("05", "publishing", "post", form="short"),
    unit("06", "publishing", "hook"),
    unit("07", "video", "sound", gen="rare"),
    unit("08", "image", "visual", dests=[{"program": "clips", "status": "pending", "date": "2026-11-15"}]),
    unit("09", "writing", "hook", strength=1, maturity="proven",
         dests=[{"program": "studio", "status": "rejected", "date": "2026-11-14", "reason": "مكرّرة"},
                {"program": "clips", "status": "accepted", "date": "2026-11-16"}]),
    unit("10", "writing", "hook", form="short", maturity="tried"),
]


def run(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = D.main(list(argv))
    return code, buf.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp)
        (self.root / "programs").mkdir()
        (self.root / "library").mkdir()
        for cid, card in CARDS.items():
            self.write_card(cid, card)
        self.write_units(UNITS)
        (self.root / "ledger.jsonl").write_text('{"date": "2026-11-16", "note": "قديم"}\n',
                                                encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write_card(self, cid, card):
        (self.root / "programs" / f"{cid}.json").write_text(
            json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")

    def write_units(self, units):
        text = "".join(json.dumps(u, ensure_ascii=False) + "\n" for u in units)
        (self.root / "library" / "units.jsonl").write_text(text, encoding="utf-8")

    def units(self):
        text = (self.root / "library" / "units.jsonl").read_text(encoding="utf-8")
        return {u["id"]: u for u in map(json.loads, text.splitlines()) if u}

    def cli(self, *argv):
        return run("--root", str(self.root), *argv)

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes()
                for p in sorted(self.root.rglob("*")) if p.is_file()}


class AcceptanceTests(unittest.TestCase):
    def acc(self, cid, n):
        return D.accepts(CARDS[cid], next(u for u in UNITS if u["id"].endswith(n)))

    def test_craft(self):
        self.assertFalse(self.acc("studio", "05"))       # publishing not in list
        self.assertTrue(self.acc("clips", "08"))         # image {} = all
        self.assertFalse(self.acc("sard", "01"))         # video not in map

    def test_per_craft_axes(self):
        self.assertTrue(self.acc("clips", "05"))
        self.assertFalse(self.acc("clips", "06"))

    def test_legacy_flat_axes(self):
        self.assertTrue(self.acc("poster", "05"))
        self.assertFalse(self.acc("poster", "06"))

    def test_forms(self):
        self.assertTrue(self.acc("clips", "01"))         # any
        self.assertFalse(self.acc("clips", "02"))        # long, card short only
        self.assertTrue(self.acc("clips", "10"))         # short
        self.assertTrue(self.acc("clips", "04"))         # missing form = any
        self.assertTrue(self.acc("studio", "02"))        # legacy list = all forms

    def test_generality(self):
        self.assertTrue(self.acc("studio", "01"))        # general
        self.assertFalse(self.acc("studio", "07"))       # rare
        self.assertTrue(self.acc("studio", "03"))        # topic:health with domain
        self.assertFalse(self.acc("clips", "03"))        # topic:health without domain
        self.assertTrue(self.acc("clips", "04"))         # topic:story
        self.assertFalse(self.acc("sard", "04"))         # no domains at all

    def test_non_branch(self):
        self.assertFalse(self.acc("claude-project", "01"))
        self.assertFalse(D.is_branch(CARDS["claude-project"]))


class CheckTests(Base):
    def assert_problem(self, needle):
        code, out = self.cli("check")
        self.assertEqual(code, 1, out)
        self.assertIn(needle, out)

    def test_good(self):
        code, out = self.cli("check")
        self.assertEqual(code, 0, out)
        self.assertIn("سليم: 10 وحدة، 5 بطاقة برنامج.", out)

    def test_digit_in_rule(self):
        self.write_units(UNITS + [unit("11", "video", "tone", rule="اكتب 3 جمل.")])
        self.assert_problem("u-2026-11-16-11: في القاعدة رقم")

    def test_arabic_indic_digit(self):
        self.write_units(UNITS + [unit("11", "video", "tone", rule="اكتب ٣ جمل.")])
        self.assert_problem("u-2026-11-16-11: في القاعدة رقم")

    def test_duplicate_id(self):
        self.write_units(UNITS + [UNITS[0]])
        self.assert_problem("المعرّف مكرَّر")

    def test_unknown_program(self):
        self.write_units(UNITS + [unit("11", "video", "tone",
                                       dests=[{"program": "ghost", "status": "pending", "date": "x"}])])
        self.assert_problem("برنامج غير معروف «ghost»")

    def test_bad_enum(self):
        self.write_units(UNITS + [unit("11", "video", "flavor", maturity="old")])
        code, out = self.cli("check")
        self.assertEqual(code, 1)
        self.assertIn("axis غير معروفة «flavor»", out)
        self.assertIn("maturity غير معروفة «old»", out)

    def test_bad_card_enum(self):
        self.write_card("clips", {**CARDS["clips"], "status": "dead"})
        self.assert_problem("حالة غير معروفة «dead»")

    def test_id_stem_mismatch(self):
        self.write_card("other", {**CARDS["sard"]})
        self.assert_problem("بطاقة other: المعرّف «sard» لا يطابق اسم الملف")

    def test_duplicate_destination_and_bad_ledger(self):
        d = [{"program": "clips", "status": "pending", "date": "x"}] * 2
        self.write_units(UNITS + [unit("11", "video", "tone", dests=d)])
        with open(self.root / "ledger.jsonl", "a", encoding="utf-8") as f:
            f.write("not json\n")
        code, out = self.cli("check")
        self.assertIn("وجهتان للبرنامج «clips»", out)
        self.assertIn("السجل سطر 2", out)


class PlanTests(Base):
    def test_human(self):
        code, out = self.cli("plan")
        self.assertEqual(code, 0)
        self.assertIn("استوديو المقاطع (clips) — قائم: 4 وحدة مرشّحة", out)
        self.assertIn("السرد (sard) — مقترح: 2 وحدة مرشّحة", out)
        self.assertNotIn("poster", out)
        self.assertNotIn("claude-project", out)
        self.assertIn("  u-2026-11-16-10  [الكتابة، الافتتاح، قصير]  ", out)

    def test_json(self):
        code, out = self.cli("plan", "--json")
        doc = json.loads(out)
        progs = {p["program"]: p for p in doc["programs"]}
        self.assertEqual([p["program"] for p in doc["programs"]], ["clips", "sard", "studio"])
        clips = [c["unit"] for c in progs["clips"]["candidates"]]
        self.assertEqual(clips, ["u-2026-11-16-01", "u-2026-11-16-04", "u-2026-11-16-05", "u-2026-11-16-10"])
        self.assertNotIn("u-2026-11-16-08", clips)   # already has destination
        yas = [c["unit"] for c in progs["studio"]["candidates"]]
        self.assertNotIn("u-2026-11-16-09", yas)
        c = progs["clips"]["candidates"][1]
        self.assertEqual(set(c), {"unit", "rule", "craft", "axis", "form", "generality", "strength", "maturity"})
        self.assertEqual(c["form"], "any")
        self.assertEqual(progs["clips"]["status"], "active")

    def test_nothing_new(self):
        self.write_units([UNITS[6]])
        code, out = self.cli("plan")
        self.assertIn("لا جديد", out)


class ApplyTests(Base):
    def decisions(self, items, **kw):
        doc = {"date": "2026-11-17", "slug": "library-backfill", "title": "تزويد من المكتبة المشتركة",
               "decisions": items, **kw}
        path = Path(tempfile.mkdtemp()) / "d.json"
        self.addCleanup(shutil.rmtree, path.parent)
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return str(path)

    GOOD = [
        {"unit": "u-2026-11-16-01", "program": "clips", "decision": "send"},
        {"unit": "u-2026-11-16-10", "program": "clips", "decision": "send"},
        {"unit": "u-2026-11-16-02", "program": "clips", "decision": "send", "override": True, "reason": "استثناء"},
        {"unit": "u-2026-11-16-04", "program": "clips", "decision": "reject", "reason": "ضعيفة"},
        {"unit": "u-2026-11-16-08", "program": "clips", "decision": "reject", "reason": "سحب"},
        {"unit": "u-2026-11-16-05", "program": "clips", "decision": "hold", "reason": "تنتظر"},
        {"unit": "u-2026-11-16-03", "program": "studio", "decision": "send"},
        {"unit": "u-2026-11-16-01", "program": "studio", "decision": "send"},
    ]

    def test_effects(self):
        code, out = self.cli("apply", self.decisions(self.GOOD))
        self.assertEqual(code, 0, out)
        units = self.units()
        d = lambda n, p: D.dest_for(units[f"u-2026-11-16-{n}"], p)
        self.assertEqual(d("01", "clips"), {"program": "clips", "status": "pending", "date": "2026-11-17"})
        self.assertEqual(d("02", "clips")["reason"], "استثناء")
        self.assertEqual(d("04", "clips"), {"program": "clips", "status": "rejected", "date": "2026-11-17", "reason": "ضعيفة"})
        self.assertEqual(d("05", "clips")["status"], "held")
        # withdrawal replaces the pending entry
        self.assertEqual(units["u-2026-11-16-08"]["destinations"],
                         [{"program": "clips", "status": "rejected", "date": "2026-11-17", "reason": "سحب"}])
        # untouched line kept verbatim
        lib = (self.root / "library/units.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lib[6], json.dumps(UNITS[6], ensure_ascii=False))

        hp = json.loads((self.root / "outbox/clips/2026-11-17-library-backfill.json").read_text(encoding="utf-8"))
        self.assertEqual(hp["format"], "units-json")
        self.assertEqual(hp["program"], "clips")
        self.assertEqual(hp["source"], {"kind": "library", "ref": "library/units.jsonl",
                                        "title": "تزويد من المكتبة المشتركة", "date": "2026-11-17"})
        self.assertEqual([u["id"] for u in hp["units"]], ["u-2026-11-16-01", "u-2026-11-16-02", "u-2026-11-16-10"])
        self.assertEqual(hp["units"][0]["sources"], ["https://example.com/01"])
        self.assertEqual(list(hp["units"][0]), ["id", "rule", "evidence", "craft", "axis", "generality",
                                                "form", "strength", "maturity", "sources"])
        self.assertIn("البيدر لا يكتب", hp["note"])

        yp = json.loads((self.root / "outbox/studio/2026-11-17-library-backfill.json").read_text(encoding="utf-8"))
        self.assertEqual(yp["source"]["kind"], "harvest_packet")
        self.assertEqual(yp["source"]["material_kind"], "library")
        self.assertEqual(yp["library_updates"], [])
        self.assertEqual(yp["ideas"], [])
        self.assertNotIn("format", yp)
        self.assertEqual(yp["units"][0]["form"], "any")
        self.assertEqual([u["id"] for u in yp["units"]], ["u-2026-11-16-01", "u-2026-11-16-03"])

        ledger = [json.loads(x) for x in (self.root / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(ledger), 5)
        self.assertEqual(ledger[0]["note"], "قديم")
        self.assertEqual(ledger[1], {"date": "2026-11-17", "source": "library/units.jsonl",
                                     "units": ["u-2026-11-16-01", "u-2026-11-16-02", "u-2026-11-16-10"],
                                     "program": "clips", "status": "pending",
                                     "reason": "حزمة في outbox/clips/2026-11-17-library-backfill.json. تنتظر أمين الفرع."})
        self.assertEqual(ledger[2]["status"], "rejected")
        self.assertEqual(ledger[2]["units"], ["u-2026-11-16-04", "u-2026-11-16-08"])
        self.assertEqual(ledger[2]["reason"], "ضعيفة؛ سحب")
        self.assertEqual(ledger[3]["status"], "pending")
        self.assertEqual(ledger[3]["reason"], "معلّقة في المكتبة: تنتظر")
        self.assertEqual(ledger[4]["program"], "studio")
        self.assertEqual(self.cli("check")[0], 0)

    def test_default_inbox_created(self):
        self.write_card("clips", {k: v for k, v in CARDS["clips"].items() if k != "inbox"})
        code, out = self.cli("apply", self.decisions(self.GOOD[:1]))
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "outbox/clips/2026-11-17-library-backfill.json").is_file())

    def test_dry_run(self):
        before = self.snapshot()
        code, out = self.cli("apply", self.decisions(self.GOOD), "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("[تجربة]", out)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / "outbox").exists())

    def assert_error(self, items, needle, **kw):
        before = self.snapshot()
        code, out = self.cli("apply", self.decisions(items, **kw))
        self.assertEqual(code, 1, out)
        self.assertIn(needle, out)
        self.assertEqual(self.snapshot(), before)
        return out

    def test_send_to_proposed(self):
        self.assert_error(self.GOOD + [{"unit": "u-2026-11-16-10", "program": "sard", "decision": "send"}],
                          "لا إرسال إلى فرع غير قائم")

    def test_send_to_pending_definition_and_non_branch(self):
        out = self.assert_error([{"unit": "u-2026-11-16-05", "program": "poster", "decision": "send"},
                                 {"unit": "u-2026-11-16-05", "program": "claude-project", "decision": "send"}],
                                "لا إرسال إلى فرع غير قائم")
        self.assertIn("البرنامج ليس فرعًا", out)

    def test_not_accepted(self):
        self.assert_error([{"unit": "u-2026-11-16-07", "program": "clips", "decision": "send"}],
                          "الفرع لا يقبل الوحدة")

    def test_existing_non_pending(self):
        self.assert_error([{"unit": "u-2026-11-16-09", "program": "clips", "decision": "reject", "reason": "س"}],
                          "قرار سابق بحالة «accepted»")
        self.assert_error([{"unit": "u-2026-11-16-08", "program": "clips", "decision": "send"}],
                          "قرار سابق بحالة «pending»")

    def test_missing_reason(self):
        out = self.assert_error([{"unit": "u-2026-11-16-04", "program": "clips", "decision": "reject"},
                                 {"unit": "u-2026-11-16-05", "program": "clips", "decision": "hold", "reason": " "},
                                 {"unit": "u-2026-11-16-02", "program": "clips", "decision": "send", "override": True}],
                                "السبب مطلوب")
        self.assertEqual(out.count("السبب مطلوب"), 3)

    def test_duplicate_pairs(self):
        self.assert_error([self.GOOD[0], self.GOOD[0]], "الزوج مكرَّر")

    def test_existing_packet(self):
        p = self.root / "outbox/clips/2026-11-17-library-backfill.json"
        p.parent.mkdir(parents=True)
        p.write_text("{}", encoding="utf-8")
        self.assert_error(self.GOOD, "موجودة من قبل")

    def test_bad_header_and_unknowns(self):
        out = self.assert_error([{"unit": "u-x", "program": "ghost", "decision": "maybe"}],
                                "التاريخ", date="17-11-2026", slug="Bad Slug", title="")
        for needle in ("slug", "العنوان فارغ", "الوحدة غير موجودة", "البرنامج غير موجود", "send أو reject"):
            self.assertIn(needle, out)
        self.assert_error([], "قائمة القرارات فارغة")


class ApplySourceExtrasTests(Base):
    """source وextras الاختياريان في ملف القرارات."""

    GOOD = ApplyTests.GOOD
    decisions = ApplyTests.decisions
    assert_error = ApplyTests.assert_error

    SRC = {"kind": "youtube", "ref": "https://www.youtube.com/watch?v=abc", "title": "فيديو",
           "eye_report": "eye/abc.md"}
    UPD = {"unit": "u-2026-11-16-09", "added_source": "https://www.youtube.com/watch?v=abc",
           "evidence": "شاهد جديد", "maturity": "repeated"}

    def packet(self, cid):
        path = self.root / f"outbox/{cid}/2026-11-17-library-backfill.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def ledger(self):
        return [json.loads(x) for x in
                (self.root / "ledger.jsonl").read_text(encoding="utf-8").splitlines()][1:]

    def test_source_override(self):
        code, out = self.cli("apply", self.decisions(self.GOOD, source=self.SRC))
        self.assertEqual(code, 0, out)
        y = self.packet("studio")
        self.assertEqual(y["source"], {"kind": "harvest_packet", "material_kind": "youtube",
                                       "ref": self.SRC["ref"], "title": "فيديو", "date": "2026-11-17",
                                       "eye_report": "eye/abc.md"})
        self.assertEqual(y["note"], D.NOTE_HARVEST_SOURCE)
        h = self.packet("clips")
        self.assertEqual(h["source"], {"kind": "youtube", "ref": self.SRC["ref"], "title": "فيديو",
                                       "date": "2026-11-17"})
        self.assertEqual(h["note"], D.NOTE_UNITS)
        self.assertNotIn("ideas", h)
        self.assertTrue(all(e["source"] == self.SRC["ref"] for e in self.ledger()))

    def test_source_title_fallback_and_invalid(self):
        src = {"kind": "youtube", "ref": "https://x"}
        code, out = self.cli("apply", self.decisions(self.GOOD[-1:], source=src))
        self.assertEqual(code, 0, out)
        y = self.packet("studio")
        self.assertEqual(y["source"]["title"], "تزويد من المكتبة المشتركة")
        self.assertNotIn("eye_report", y["source"])
        self.assert_error(self.GOOD, "kind وref", source={"kind": "youtube", "ref": ""})

    def test_extras_merged(self):
        extras = {"clips": {"ideas": ["فكرة"], "library_updates": [self.UPD]},
                  "studio": {"ideas": ["فكرة ب"]}}
        before = self.units()
        code, out = self.cli("apply", self.decisions(self.GOOD, extras=extras))
        self.assertEqual(code, 0, out)
        h, y = self.packet("clips"), self.packet("studio")
        self.assertEqual(h["ideas"], ["فكرة"])
        self.assertEqual(h["library_updates"], [self.UPD])
        self.assertEqual(y["ideas"], ["فكرة ب"])
        self.assertEqual(y["library_updates"], [])
        self.assertEqual(self.units()["u-2026-11-16-09"], before["u-2026-11-16-09"])
        led = self.ledger()
        self.assertEqual(led[0]["updates"], ["u-2026-11-16-09"])
        self.assertEqual(led[0]["units"], ["u-2026-11-16-01", "u-2026-11-16-02", "u-2026-11-16-10"])
        self.assertNotIn("updates", led[-1])

    def test_extras_only_program(self):
        extras = {"studio": {"library_updates": [self.UPD, dict(self.UPD)]}}
        code, out = self.cli("apply", self.decisions(self.GOOD[:1], extras=extras))
        self.assertEqual(code, 0, out)
        y = self.packet("studio")
        self.assertEqual(y["units"], [])
        self.assertEqual(len(y["library_updates"]), 2)
        led = self.ledger()
        self.assertEqual([e["program"] for e in led], ["clips", "studio"])
        self.assertEqual(led[1], {"date": "2026-11-17", "source": "library/units.jsonl", "units": [],
                                  "updates": ["u-2026-11-16-09"], "program": "studio", "status": "pending",
                                  "reason": "حزمة في outbox/studio/2026-11-17-library-backfill.json. تنتظر أمين الفرع."})

    def test_extras_only_existing_packet(self):
        p = self.root / "outbox/studio/2026-11-17-library-backfill.json"
        p.parent.mkdir(parents=True)
        p.write_text("{}", encoding="utf-8")
        self.assert_error(self.GOOD[:1], "موجودة من قبل", extras={"studio": {"ideas": ["فكرة"]}})

    def test_extras_errors(self):
        out = self.assert_error(self.GOOD, "الفرع غير قائم",
                                extras={"sard": {"ideas": ["فكرة"]}, "ghost": {"ideas": ["فكرة"]},
                                        "clips": {"ideas": [""], "library_updates": [
                                            {"unit": "u-missing", "added_source": "x"},
                                            {"unit": "u-2026-11-16-01"}]}})
        self.assertIn("إضافات ghost: البرنامج ليس فرعًا معروفًا", out)
        self.assertIn("تحديث لوحدة غير موجودة «u-missing»", out)
        self.assertIn("تحديث بلا added_source", out)
        self.assertIn("ideas يجب", out)


class SheetsTests(Base):
    def read(self, rel):
        return (self.root / "branches" / rel).read_text(encoding="utf-8")

    def test_deterministic(self):
        self.assertEqual(self.cli("sheets")[0], 0)
        first = self.snapshot()
        self.cli("sheets")
        self.assertEqual(self.snapshot(), first)
        self.assertFalse((self.root / "branches/claude-project").exists())

    def test_active_sheet(self):
        self.cli("sheets")
        text = self.read("clips/دفتر المهارات.md")
        self.assertTrue(text.startswith("# دفتر مهارات: استوديو المقاطع\n\n- الفرع: clips\n- حالته: قائم\n"))
        self.assertIn("- آخر قرار: 2026-11-16\n- الوحدات: 2 فاعلة، 0 مستبعدة.\n", text)
        self.assertIn(D.SHEET_NOTE, text)
        self.assertLess(text.index("## الكتابة"), text.index("## الصور"))
        self.assertIn("### الافتتاح\n- " + UNITS[8]["rule"] + " — مثبتة، قوة 1، كل قالب، اعتُمدت. (09)", text)
        self.assertIn("— مكرَّرة، قوة 2، كل قالب، تنتظر الأمين. (08)", text)
        self.assertNotIn("## مستبعدة", text)
        self.assertTrue(text.endswith("(08)\n") and not text.endswith("\n\n"))

    def test_excluded_and_empty(self):
        self.cli("sheets")
        text = self.read("studio/دفتر المهارات.md")
        self.assertIn("- الوحدات: 0 فاعلة، 1 مستبعدة.", text)
        self.assertIn("## مستبعدة\n- " + UNITS[8]["rule"] + " — مرفوضة: مكرّرة. (09)\n", text)
        poster = self.read("poster/دفتر المهارات.md")
        self.assertIn("- حالته: ينتظر التعريف", poster)
        self.assertIn("- آخر قرار: لا شيء بعد", poster)
        self.assertTrue(poster.endswith("لا وحدات بعد.\n"))

    def test_proposed_preview_and_sorting(self):
        units = UNITS + [unit("11", "writing", "hook", strength=2, maturity="proven"),
                         unit("12", "writing", "hook", strength=2, maturity="proven"),
                         unit("13", "writing", "structure", maturity="candidate")]
        self.write_units(units)
        self.cli("sheets")
        text = self.read("sard/دفتر المهارات.md")
        self.assertIn("- حالته: مقترح\n- آخر قرار: لا شيء بعد\n- الوحدات: 5 مرشّحة.\n", text)
        self.assertIn(D.PREVIEW_NOTE, text)
        order = [text.index(f"({n})") for n in ("11", "12", "09", "10", "13")]
        self.assertEqual(order, sorted(order))
        self.assertLess(text.index("### الافتتاح"), text.index("### البنية"))
        self.assertIn("— مجرَّبة، قوة 2، قصير. (10)\n", text)
        self.assertNotIn("تنتظر الأمين", text)

    def test_index(self):
        self.cli("sheets")
        text = self.read("الفهرس.md")
        rows = [r for r in text.splitlines() if r.startswith("| ") and "---" not in r][1:]
        self.assertEqual(rows, [
            "| استوديو المقاطع | clips | قائم | 2 | 0 | 4 |",
            "| ناشر | poster | ينتظر التعريف | 0 | 0 | 1 |",
            "| السرد | sard | مقترح | 0 | 0 | 2 |",
            "| استوديو الفيديو | studio | قائم | 0 | 1 | 4 |",
        ])


class RootTests(Base):
    def test_env_root(self):
        import os
        old = os.environ.get("BAIDAR_ROOT")
        os.environ["BAIDAR_ROOT"] = str(self.root)
        try:
            code, out = run("check")
        finally:
            if old is None:
                del os.environ["BAIDAR_ROOT"]
            else:
                os.environ["BAIDAR_ROOT"] = old
        self.assertEqual(code, 0, out)

    def test_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(run("bogus")[0], 1)


if __name__ == "__main__":
    unittest.main()
