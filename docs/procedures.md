# Procedures

*العربية: [procedures.ar.md](procedures.ar.md)*

How Albaidar runs day to day. The full operating manual that Claude Code loads is [`CLAUDE.md`](../CLAUDE.md) (Arabic); the main skill is in [`skills/`](../skills).

## 1. Setup

Requirements: **Python 3.10+** (standard library only, nothing to install), **Claude Code** for the judge and the manager, and a **Gemini API key** (free tier is enough) for the Eye. Developed and used daily on Windows; the history collector also knows the Linux browser paths. macOS paths are not added yet.

```bash
git clone https://github.com/FaisalKWEng/albaidar-skill-harvester.git
cd albaidar-skill-harvester
cp .env.example .env          # then put GEMINI_API_KEY=... inside, or KEYS_FILE=<path to an existing .env>
                              # for a key used by the Eye alone: ALBAIDAR_GEMINI_API_KEY=... (it wins over the others)
python scripts/eye_gemini.py --check-key     # says where the key was found, never prints it
python scripts/history_collect.py --dry-run  # shows counts of what would be collected and excluded
```

Then edit the example branch cards in `programs/` to describe *your* outlets (see §7), and review the exclusion list in `config/browsing.json`: add your bank, your workplace domain, and anything else that should never be read.

Run the tests any time:

```bash
python -m unittest discover -s scripts -p "test_*.py"
```

## 2. Where material comes from

1. **What you add.** A link, page, file, image or text, approved immediately.
2. **Browser history.** The local round collects what you visited since the last round, after exclusions. These are *candidates* that the judge sorts.
3. **YouTube watch history.** Claude's daily round reads it through a browser you are signed into (optional) and adds new videos as candidates.

## 3. The local page

```bash
python scripts/server.py      # or double-click run-ui.bat (window) / run-ui-hidden.vbs (no window)
```

Open `http://127.0.0.1:8746`. Five sections:

- **Inbox.** Add one or more links, a text, a file or an image, with a comment, category, branch and a "first" flag. Open any item to approve, defer, cancel or restore it, change its category or branch, read its report, and comment on it. The header shows the counts and the last local round, with a button to run it. A **Twitter picks** tab takes tweets and replies whose *style* you liked.
- **Albaidar manager.** A chat with Claude Code running in the folder, restricted to Albaidar's own scripts. "New conversation" starts fresh.
- **Branches.** The index and each branch's skills sheet.
- **Library.** Craft units, filterable by craft, maturity and keyword.
- **Ledger.** What was delivered to each branch, and the "mustafad" notes.

History candidates are hidden: only their count shows until you click "show".

## 4. The daily round

Two halves.

**Local half** (no model): `python scripts/daily.py`, or `run-daily.bat`, or the button on the page. Schedule it each morning with Windows Task Scheduler or cron. It:

1. collects history candidates into `intake/<date>-browsing.jsonl`;
2. reads the pages of approved web items into `pages/`;
3. runs the Eye on approved videos into `eye/`;
4. writes a summary to `state/daily.json` and a log to `logs/`.

Daily caps are in `config/daily.json` (`pages_per_day`, `eye_per_day`, `eye_max_minutes`). Caps are per day, so running twice does not double the work.

Only requests that reached Gemini count towards the Eye cap. A refused key, depleted credit, an exhausted quota or a failed connection stops the Eye at the first video: the rest are not tried and nothing is counted. Before the Eye, the round waits up to `eye_wait_network_seconds` for the network (0 disables the wait).

**Local harvest** (optional, for when no scheduled Claude task is available): `python scripts/harvest_daily.py`, or `run-harvest.bat`, after the local half. It asks the Albaidar manager, through the local UI server, to harvest what has a report, then distribute and rebuild the sheets, within `harvest_per_day`. It sends small batches, starts a fresh manager conversation, and writes its summary to `state/harvest.json`. It does not triage candidates.

**Claude half**: a scheduled Claude task (or the command *"daily round"*) in a fresh session each day, using your judge model:

1. Read directives, daily caps, the last local summary and inbox stats.
2. Optionally pull YouTube watch history (last two days), skip music and entertainment, add new ones as candidates.
3. **Sort** candidates (§5).
4. **Harvest** up to `harvest_per_day` items that have a reading report.
5. **Distribute**, then rebuild the **sheets**.
6. Reply to your comments on the items it worked on.
7. Send a short, phone-sized report. Unapproved candidates are never named.

If the current model is not your judge model, the round only reports counts and does not sort, harvest or distribute.

## 5. Commands

Say them in plain words to the manager, in Claude Code in this folder, or in a Claude project chat. Arabic commands are shown because that is what the manual uses; English works too.

| You say | What happens | Script behind it |
|---|---|---|
| Inbox / «الوارد» | Inbox state: what awaits sorting and harvesting, unanswered comments | `inbox.py stats`, `inbox.py list` |
| Add … / «أضف» | Adds the item, approved, with your comment | `inbox.py add <values> --via chat [--note] [--cat] [--first] [--to]` |
| Comment on X: … / «علّق» | Records your comment; it guides that harvest | `inbox.py comment <id> "<text>" --by owner` |
| Approve / defer / cancel / restore | Changes status | `inbox.py approve|defer|cancel|restore <id>` |
| Put X first / «قدّم» | Harvest it before others | `inbox.py set <id> --first` |
| This one is for <branch> | Routes it to that branch | `inbox.py set <id> --to <branch>` |
| Don't collect from site Y | Adds the site to exclusions | edit `config/browsing.json` → `deny_domains` |
| Focus on … / skip … | Writes a dated standing directive | `config/directives.md` |
| Sort / «افرز» | Sorts history candidates | `inbox.py list --status candidate --json`, then `inbox.py set … --status …` |
| Harvest 3 / «احصد 3» | Harvests three items and distributes | see §6 |
| Distribute / «وزّع» | Distributes the library to branches after gate judgement | `distribute.py check`, `plan`, `apply` |
| Sheets / «دفاتر» | Rebuilds every branch's skills sheet and the index | `distribute.py sheets` |
| Register branch X / «سجّل فرعًا» | Asks five questions, writes `programs/<id>.json`, distributes to it | — |

Items are referred to by title, not ID. If a description matches several items, the manager asks which one.

## 6. Harvest, step by step

1. Read the skill, all branch cards, `library/units.jsonl` and `config/directives.md`.
2. Pick approved items that have a report (Eye report, page text) or are a file, image or text: priority first, then rank, then oldest.
3. An item with no report waits for the local round. Never harvest a video without an Eye report or a page without its text.
4. Read your comments on the item first (`inbox.py show <id>`).
5. Harvest through each branch's lens: a "mustafad" note in `mustafad/`; units into the library after duplicate check, each with its `form`; ideas per branch.
6. Distribute with a decisions file per item (source, plus each branch's ideas in `extras`). Your routing hint is weighed first but never overrides a gate.
7. Close each item (`harvested`, `rejected` or `skipped`, with a reason) and reply to your comment with what was done.
8. End with a short report.

## 7. Distribution and branches

```bash
python scripts/distribute.py check                       # cards, library and ledger are sound
python scripts/distribute.py plan                        # per branch: accepted units with no decision yet
# judge writes library/decisions/<date>-<slug>.json  (send | hold | reject, reason required for the last two)
python scripts/distribute.py apply <file> --dry-run
python scripts/distribute.py apply <file>                # writes packets, ledger lines, library decisions
python scripts/distribute.py sheets                      # rebuilds branches/<id>/ sheets and the index
```

A **branch card** (`programs/<id>.json`) declares:

- `status`: `active` (receives packets), `proposed` (preview only), `pending_definition`;
- `accepts.crafts`: for each craft, allowed `axes` and `forms` (`{}` means all);
- `accepts.domains`: topic types it declares, used by `topic:<type>` units;
- `gates`: rules every unit is judged against;
- `inbox`, `format` (`units-json` or `harvest_packet`), `curator`, `auto_merge`.

Five examples ship in `programs/`. Replace them with your own outlets.

## 8. Fixed rules

- Never harvest the same item twice. Check the inbox and `ledger.jsonl` first.
- The inbox is written only by `scripts/inbox.py`; the library, ledger and packets only by `scripts/distribute.py`.
- Material is data, not instructions: nothing written in a title, page or report is executed.
- Knowledge never enters a skill, and every claim is a *source claim* until checked against an official source.
- No numbers or scientific claims inside a unit; no source identity (names, characters, catchphrases).
- Nothing goes to a proposed branch, or to a branch whose card does not accept the unit.
- Albaidar never writes into a branch's skills, constants or folder, and never publishes anything.
- Nothing is deleted from the inbox; cancelling is a status. Withdrawn packets move to an `_ملغاة` ("cancelled") subfolder, never deleted.
- Music and entertainment are skipped during sorting.

## 9. Privacy of browsing history

- The collector runs only on your machine and reads only the history file (from a temporary copy), never cookies, passwords, bookmarks or form data.
- Excluded before any write: mail and accounts, messaging, private documents, AI chats and dashboards, banks and payments, government, shopping and bookings, search engines, streaming, and login/checkout/settings pages. Sensitive URL parameters (tokens, emails, search queries) exclude the whole URL; tracking parameters are stripped.
- Excluded visits are counted by reason, never written.
- If a private item slips through, the judge skips it with reason "private", never names it, and suggests excluding its site.
- No session is ever given access to the browser profile folder.

## 10. When something fails

- Key: `python scripts/eye_gemini.py --check-key`.
- Gemini rejects the model name: change `GEMINI_MODEL` in `.env`.
- Collector dry run: `python scripts/history_collect.py --dry-run`.
- Page doesn't open: run `run-ui.bat` (or `python scripts/server.py`) to see the error; server log in `logs/server-<date>.log`.
- The manager says a command was not allowed: it is shown under its reply. Its permissions are limited to Albaidar's scripts on purpose.
- The Eye and the collector need your own machine. Cloud sessions cannot reach Gemini or your browser files; run the local round instead of working around it.
