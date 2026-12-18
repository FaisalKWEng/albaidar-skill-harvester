# Albaidar — البيدر

**Turn what you already watch and read into reusable content skills, automatically.**

**Version 1.1** (2026-12-18) · [Changelog](CHANGELOG.md) · Download the skill: [English](https://github.com/FaisalKWEng/albaidar-skill-harvester/raw/main/dist/1.1/albaidar-skill-en.zip) · [Arabic](https://github.com/FaisalKWEng/albaidar-skill-harvester/raw/main/dist/1.1/albaidar-skill-ar.zip)

*العربية: [README.ar.md](README.ar.md)*

Your browsing and YouTube history are a daily record of what actually grabbed your attention: the video with the perfect opening, the thread you read to the end, the explainer whose pacing kept you watching. Albaidar ("the threshing floor") mines that record every morning, on your own machine, with private sites stripped out before anything is written. Then it **harvests each item once**, extracts the *methods* behind it, and **distributes them as skills to every outlet you publish in**.

It runs with [Claude Code](https://claude.com/claude-code) as the judge and manager, Gemini as "the Eye" that watches videos, and plain Python scripts for everything else.

```
 browser history ─┐                               ┌─▶ video studio  ─▶ skills sheet
 YouTube history ─┼─▶ inbox ─▶ sort ─▶ read ─▶ harvest ─▶ library ─▶ gates ─┼─▶ clips studio  ─▶ skills sheet
 what you add  ───┘   (you      (judge) (Eye,   (4 layers)  (units)  (judge) ├─▶ poster        ─▶ skills sheet
                      control)          pages)                              └─▶ "mustafad" notes (knowledge & tools)
```

## What it does

- **Collects** candidates from your browser history (Chrome, Edge, Brave, Firefox) and, optionally, YouTube watch history, excluding mail, banking, government, AI chats, shopping, search and login pages *before* writing anything.
- **Lets you drop in anything**: links, pages, screenshots, files, text, plus a comment on what to look for. A "Twitter picks" box takes tweets whose *style* you liked.
- **Sorts** candidates with an AI judge: approve, defer or skip, each with a reason. You can override anything.
- **Reads**: the Eye (Gemini) writes a timestamped report of what was said and shown in a video; the page reader fetches page text.
- **Harvests once on four layers**: *craft* (reusable methods), *knowledge* (facts, kept out of skills), *tools*, and *ideas*.
- **Classifies** each craft unit: one imperative rule + evidence, tagged by craft, axis, form, generality, strength and maturity.
- **Distributes** by algorithm: each branch declares what it accepts and its gates; the judge sends, holds or rejects with the gate named; a script writes packets, a ledger and per-branch skills sheets.
- **Never publishes and never writes into a branch's own skills.** Each branch's curator decides.

Read the full idea: [docs/idea.md](docs/idea.md).

## Quick start

```bash
git clone https://github.com/FaisalKWEng/albaidar-skill-harvester.git
cd albaidar-skill-harvester
cp .env.example .env                          # add your GEMINI_API_KEY
python scripts/eye_gemini.py --check-key
python scripts/history_collect.py --dry-run   # see what would be collected / excluded
python scripts/server.py                      # open http://127.0.0.1:8746
```

Then:

1. Edit the example branches in `programs/` to match your own outlets.
2. Add your bank, workplace and anything private to `config/browsing.json`.
3. Schedule `python scripts/daily.py` (or `run-daily.bat`) every morning.
4. Open Claude Code in this folder and say **"harvest 3"**, or schedule a daily Claude task that runs the round.

Python 3.10+ standard library only. Developed on Windows; Linux browser paths included; macOS paths not yet.

## Repository map

| Path | What it is |
|---|---|
| `CLAUDE.md` | Operating manual Claude Code loads in this folder (Arabic commands; English in `docs/procedures.md`) |
| `skills/albaidar/` | The main skill, English |
| `skills/albaidar-ar/` | The main skill, Arabic |
| `docs/idea.md`, `docs/idea.ar.md` | The idea |
| `docs/procedures.md`, `docs/procedures.ar.md` | Setup, daily round, commands, rules, privacy |
| `scripts/` | `inbox.py` (the only door to the inbox), `history_collect.py`, `page_reader.py`, `eye_gemini.py`, `daily.py`, `distribute.py`, `server.py`, and 140 tests |
| `ui/` | The local page: inbox, manager chat, branches, library, ledger |
| `programs/` | Branch registry: example cards to replace with yours |
| `config/` | Exclusions, daily caps, standing directives, server settings |
| `intake/ eye/ pages/ library/ branches/ outbox/ mustafad/` | Your data. Git-ignored, so your history never lands in the repo |

## Install the skill elsewhere

The skill works on its own in Claude: copy `skills/albaidar/` (or `skills/albaidar-ar/`) into your Claude skills, and it will harvest and classify any item you give it in chat, even without the scripts.

## Privacy

Your history stays on your machine. The collector reads only the history database from a temporary copy, applies exclusions before writing, and stores counts, not URLs, of what it excluded. The UI server binds to `127.0.0.1` only and requires a per-run token for writes. Data folders are git-ignored. Details: [docs/procedures.md §9](docs/procedures.md#9-privacy-of-browsing-history).

## Tests

```bash
python -m unittest discover -s scripts -p "test_*.py"
```

## License

MIT. See [LICENSE](LICENSE).
