# How I worked with AI

## Tools and models

- **Coding assistant:** Claude Code (VS Code extension), model Claude Opus 5.5, for analysis, code, tests, live runs and drafting the non-personal documents.
- **Ledgerline's own LLM** (Anthropic API, live runs):
  - Claude Opus 5.5: the starter's default and the escalation model.
  - Claude Haiku 5.5: the recommended default.
  - Claude Sonnet 5.5: compared only.
- **Offline tests:** the fake client, with recorded model replies, so the 529 tests pass with no network or key.

## How I set up context

- **No `CLAUDE.md` or rules file.** I introduced the codebase in the session itself: "go through the entire code setup … check the docs folder". The assistant read every doc, every source file, the reference data and the risky documents.
- **I wrote `FIRST_HOUR.md` myself first** (commit `2b2ae6c`), before any code change. The Issue 1 reproduction script (`eval/replicate_issue1.py`, commit `822d44e`) also came before the session.
- **Planning was in documents, not a planning mode:** `ISSUES.md` (29 issues), then `SOLUTION_PLAN.md` (7 batches, ordered by risk and dependency). I reviewed both before any code was written ("do not start code").

## My workflow

- **One batch at a time** (B1 to B7), each as one commit that I made myself from a command the assistant gave me.
- **Tests first:** for each batch the assistant wrote the tests first and ran them against the previous commit to show they fail, then implemented. Each batch's "before" logs are in `evidence/bN/`.
- **Two checks after every batch:**
  - *Offline:* a code-only batch run, where the model returns correct fields but always says "no review". It shows what code alone catches.
  - *Live:* a run on real models. I insisted on real live evidence rather than fake-model evidence for the findings.
- **Spend:** I set a hard spending limit for live runs. The assistant added a `--max-cost-usd` cap to the batch command and ran small smoke tests before full runs.
- **I read each batch report** and checked its numbers against the evidence files before committing.

## Where the AI was wrong

1. **Its first findings evidence came from a fake model.** The F1–F3 evidence was scripted `FakeClient` replies, not runs of the starter. I pushed back ("it is so lame to tell u run it using the fake llm"). The real evidence came later from live runs: the starter crashes on every document on Opus and Haiku. *Transcript: search "fake llm".*
2. **A masking bug I went along with at first.** I accepted the B6 account-masking design. The first live run showed every model returning dev_014's invoice number as `CN-XXXXX4417`: the regex had treated `2026-04417` as an account number. It was caught because grounding sent dev_014 to review. The regex was fixed, a regression test now covers every labelled invoice number, and all three models were re-run. *Transcript: search "CN-XXXXX4417".*
3. **It reported the working tree as the starter.** A probe meant to capture the starter's raw reply actually imported the working-tree code, because of the directory it ran from. It noticed from the printed module path and re-ran it from the starter snapshot. *Transcript: search "That probe imported the working-tree code".*
4. **Escaping bugs in its own helper scripts.** A `\b` in a regex became a backspace character, which broke credit-note detection (B4), and `\n` became real newlines inside an f-string (B6). Both were caught by failing tests, and a scan for control characters was added. *Transcript: search "backspace".*
5. **Overconfident numbers.** It estimated about $25 would be needed for the live runs before checking real model prices; the actual spend was a small fraction of that. It wrote "10 crash" where its own log showed 9, "208 tests" for 207, and "38 accounts" where the vendor master has 37. I corrected the reports against the logs.
6. **It treated my own work as unknown.** It read my stashed parsing work as possibly its own. I told it to ignore the stash, and it wrote its own parser.

## What I deliberately didn't delegate, and why

- **My own words, as the rules require:** `FIRST_HOUR.md`, `RULINGS.md`, `REFLECTION.md` and the stakeholder replies in `DECISIONS.md`. The assistant gave me factual notes only.
- **Choices with business weight:**
  - the order of the batches;
  - the default model (Haiku with Opus escalation, measured, but my call against the AP Head's "most accurate model" request);
  - what goes into the rulings;
  - the final rollout recommendation.
- **Commits and spending:** I ran every commit, and I set the spending limit.

## Time

- **First hour:** reading and `FIRST_HOUR.md`, around 11:00 on 29 Nov (commits `2b2ae6c`, `822d44e`).
- **Main session, 29 Nov, ≈ 19:30–23:00 (about 3.5 h):** analysis and the issue list (about 45 min), then B1–B7 with live runs (about 2.5 h; commits 20:54 → 22:53).
- **Write-ups:** RULINGS, REFLECTION, stakeholder replies and the eval report: _(add your own time)_.

## Transcripts

- `ai-logs/README.md`: instructions.
- `ai-logs/ISSUE_CATALOG.md`: all 29 issues, by batch, with status.
- `ai-logs/B1_REPORT.md` … `B7_REPORT.md`: problem, fix and proof per issue, per batch.
- _(add)_ `ai-logs/00_first_hour_*.md`: the first-hour session export.
- _(add)_ `ai-logs/01_claude_code_main_session.md`: this session, exported with `/export` (redact the `.env` key if it appears).
