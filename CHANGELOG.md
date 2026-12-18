# Changelog

*العربية: [CHANGELOG.ar.md](CHANGELOG.ar.md)*

Versions are numbered `major.minor`: a new minor number (1.1, 1.2 …) for added rules and features, a new major number (2.0) for changes that break existing folders or branch cards.

## 1.1 — 2026-12-18

- **Twitter picks, full rules in the skill (EN + AR).** The skill now carries the same rules as `CLAUDE.md`: how to tell a reply from a standalone tweet, recording the type with `inbox.py set --pick-type`, the owner's choice always winning, commenting when the type stays unclear, harvesting a reply with the context it answers, and routing to the poster branch first.
- **Version numbers.** Added `VERSION`, this changelog in English and Arabic, and the version in both READMEs and both skills. Each release is tagged on GitHub (`v1.0`, `v1.1` …).
- **Two downloads per release:** `albaidar-skill-en.zip` (English skill) and `albaidar-skill-ar.zip` (Arabic skill), each ready to drop into Claude as a skill.

## 1.0 — 2026-12-01

First public release: local history collector with exclude list, inbox, page reader, the Eye (Gemini), distribution to branches, local page with the Albaidar manager, daily round, and the main skill in English and Arabic.
