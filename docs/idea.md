# The idea behind Albaidar

*العربية: [idea.ar.md](idea.ar.md)*

**Albaidar** (البيدر, "the threshing floor") is where a harvest is beaten and sorted: grain goes one way, straw another.

## The problem

You already spend hours a week watching and reading things that teach you how to make better content: a video with a perfect opening, a thread with a sharp structure, an explainer whose pacing kept you to the end. You learn from them in the moment, and then it is gone. Bookmarks pile up and are never opened again.

## The insight: your history already knows what grabs you

You don't need to decide what to study. **Your browsing history and your YouTube watch history are a record of what actually caught your attention**, not what you think should. Every day they quietly collect the material that worked on you.

Albaidar mines that record:

1. It collects candidates from your browser history and YouTube history every morning, on your own machine, after stripping anything private (mail, banking, government, logins, AI chats, shopping, search).
2. You can also drop anything in by hand: a link, a page, a screenshot, a file, a note, plus a comment on what to look for.
3. An AI judge sorts the candidates: keep, defer, or skip, with a one-line reason. You can override any decision.

## Harvest once, on four layers

Each kept item is harvested **once**, into four layers:

| Layer | What it is | Where it goes |
|---|---|---|
| **Craft** | A reusable method that survives a change of topic | A *unit card* in the shared library |
| **Knowledge** | A fact, number or claim | A "mustafad" (learned) note, marked *source claim* until verified. Never into a skill |
| **Tools** | A tool, setting, command or workflow | The tools section of the note |
| **Ideas** | A topic or angle for one of your outlets | That outlet's idea list, without numbers |

The **transfer test** decides craft: *would this still work if the whole topic changed?* If yes, it is a unit. The source's identity (channel name, catchphrases, characters) is never harvested, only the principle behind it.

## A unit is one imperative sentence plus evidence

```
rule:        Open with the result, then rewind to how you got there.
evidence:    00:00-00:12 shows the finished dashboard before any explanation
craft:       writing | video | image | publishing
axis:        hook | structure | pacing | tone | visual | explain | suspense | sound | ending | ...
form:        any | short | long
generality:  general | topic:<type> | rare
strength:    1 | 2
maturity:    candidate → repeated → tried → proven
```

Units seen in three independent sources become *repeated*. Only real use and publishing results can make them *tried* or *proven*.

## Distribute to every outlet, not just one

Most people produce in several places: long videos, shorts, posts, articles. Albaidar keeps a **registry of branches** (`programs/*.json`). Each branch declares what it accepts (crafts, axes, forms, topic domains) and its **gates**: rules it never breaks.

Distribution is an algorithm, not a mood:

1. A script computes which units each branch's card accepts.
2. The AI judges each candidate against that branch's gates: **send**, **hold** or **reject**, with the gate named as the reason.
3. The script writes a packet into each branch's inbox, a delivery ledger, and a per-branch **skills sheet**.

Albaidar never writes into a branch's own skills. Each branch has a curator (you, a session, or a skill) who decides what gets merged.

## Two eyes

- **The Eye** (Gemini) watches a public YouTube video and writes a neutral report: what was said, what was shown, where each cut fell, with timestamps. The judge reads the report, not the video.
- **The page reader** fetches the text of a web page.

Both run on your own computer, inside a daily local round.

## Your control, at every step

- Anything you add yourself is approved immediately.
- Every item can be approved, deferred, cancelled, restored, prioritised, routed to a branch, and commented on. A comment is an instruction for that harvest, and Albaidar replies with what it did.
- Nothing is ever deleted: cancelling is a status.
- Standing directives ("focus on hooks", "skip news") live in `config/directives.md`.
- A local page gives you the inbox, a chat with the **Albaidar manager** (Claude Code running in the folder), branches, the library and the ledger.

## Privacy by design

- The history collector reads only the history database, never passwords or cookies.
- Exclusions are applied **before anything is written**. Excluded visits are counted, never stored.
- Candidate titles stay hidden in the UI until you ask to see them, and unapproved candidates are never named in reports.
- The UI server listens on `127.0.0.1` only and needs a per-run token for any write.
- Keys stay in your own `.env` and are never printed.

## What it is not

Albaidar does not publish anything. It delivers *skills*, not content. What you make with them is up to you and your tools.
