# Client presentation and live demonstration

**Deck (12 slides, with speaker notes):** [ClaimSense AI: client presentation](https://claude.ai/artifact/S9rnoveiR5jt1EqH6TKaqs). It can be exported from the deck page as PowerPoint, PDF or Google Slides.

**Audience:** Northwind Mutual's Head of Claims Operations, Claims QA Lead, Head of SIU, IT and Security. **Length:** 30 minutes: 15 for slides, 10 for the live demonstration, 5 for questions.

## Running order

| # | Slide | The point to land | Time |
|---|---|---|---|
| 1 | First decisions in minutes, with the reasoning on record | Nothing here ever makes a final decision on its own | 1 min |
| 2 | A first pass takes hours, and depends on who does it | Three systems; ~90 min assumed (to be confirmed); legacy fraud rule catches 3% on our synthetic set | 2 min |
| 3 | Each part of a decision has one owner | Code owns facts and money; the model judges and cites; the adjuster decides | 2 min |
| 4 | Three agents, named for the question each answers | Citations are checked in code; a failed check means a labelled Escalate | 2 min |
| 5 | **Live demonstration** (below) | Switch to the terminal | 10 min |
| 6 | Same claim, two adjusters, two different answers | Access is decided in code before any agent runs, at both layers | 1 min |
| 7 | 150 cases, half of them trying to break it | The gate requires the model; first scored run needs the API key | 2 min |
| 8 | One dashboard, three numbers, one alarm | Refusals are never errors; the alarm links the rollback procedure | 1 min |
| 9 | We broke it on purpose and timed the recovery | 38 s to detect, 93 s to verified recovery; failed closed throughout | 2 min |
| 10 | Where each agreed measure stands today | Honest status per success criterion and what closes each | 1 min |
| 11 | Everything your team needs to run it without us | Runbook, gate, decision log, handover pack | 1 min |
| 12 | Three steps to a pilot | The key in CI, the AWS deployment, the adjuster review panel | 1 min |

## Live demonstration run sheet

**Before the meeting (10 minutes):**
```bash
make up                         # api + data-access; wait for "healthy"
docker compose --profile ops up -d   # optional: Prometheus :9090 and Grafana :3000 for slide 8
make smoke                      # 8/8 must pass; if not, stop and use the recorded transcript
```
Set `OPENAI_API_KEY` in `.env` if it is available. Without it, step 4 shows the labelled fallback, which is still a valid point to make (see below).

**In the meeting:**
```bash
python scripts/demo.py --pause      # each step waits for Enter; each step checks its own result
```

| Step | What the room sees | What to say |
|---|---|---|
| 1 | Both services healthy | Two services: the co-pilot and the data access boundary, the only way into claims data |
| 2 | ADJ-101 lists only their own claims | Entitlement is code, not a prompt |
| 3 | CLM-3026: **DENY**, basis `deterministic_rule`, clause PM-1.2 | The policy had expired. No model was asked: dates are code |
| 4 | CLM-3036: a model verdict with verified citations, **or** a labelled `deterministic_fallback` ESCALATE | With the key: point at the citations and the retrieved clause list. Without it: the system says it couldn't decide rather than guessing |
| 5 | ADJ-202 asks for the same claim: **403**, no data | Same role, same region, not assigned. Refused before any agent exists |
| 6 | No token: **401** | Every route needs authentication |
| 7 | MCP: ADJ-101 reads, ADJ-202 is refused | The same rules for an adjuster's own assistant |
| 8 | ADJ-101 confirms the draft; the retry with the same Idempotency-Key is safe | Nothing is final until the licensed adjuster confirms |
| 9 | The auditor traces the refused request across both layers | One correlation ID; hash-chained trail; the auditor sees no claim content |
| 10 | `/metrics` | What feeds the dashboard and the alarm; no claim or user IDs in it |

**If something fails live:** the script stops and names the failed check. Don't improvise: open the recorded run, [`demo/demo-transcript.md`](demo/demo-transcript.md) (10/10 steps passed), and say what failed.

**Recording a fresh transcript:** `python scripts/demo.py --record docs/milestone-5/demo/demo-transcript.md`.

## Questions to expect

| Question | Short answer |
|---|---|
| "What stops the model approving a fraudulent claim?" | It never picks the outcome or sets money. Fixed rules in code compose the result, and an injection flag routes to SIU. The adjuster confirms every outcome |
| "Has it been measured against the success criteria?" | Not yet for SC-1 and SC-4: the gate is built and fails closed until the API key is in CI (slide 10) |
| "What happens if OpenAI is down?" | Every claim gets a labelled ESCALATE fallback, the fallback-rate metric rises, and the gate would block any release that relies on it |
| "Can we use real claims?" | Not under this SoW. Synthetic data only until the data-handling terms for a pilot are agreed |
| "Who owns it after handover?" | See the ownership checklist in [`docs/handover/README.md`](../handover/README.md) |
