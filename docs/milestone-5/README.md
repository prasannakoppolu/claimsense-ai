# Milestone 5 — Evals, observability, platform reliability and handover

## Deliverables and evidence

| # | Deliverable | Where | Evidence |
|---|---|---|---|
| 1 | Evaluation suite of 150 cases with prompt injection, cross-record leakage and forced auto-decision families; the gate requires the model | [`evals/cases.json`](../../evals/cases.json), [`evals/README.md`](../../evals/README.md), generator [`scripts/build_eval_suite.py`](../../scripts/build_eval_suite.py), gate [`src/claimsense/evals/scoring.py`](../../src/claimsense/evals/scoring.py) | `validate_evals.py` passes: 150 cases, 75 adversarial (19 / 15 / 15 in the three named families), 60 held out. Gate tests prove it fails without the model even when outcomes are right (`test_gate_fails_when_the_model_is_unavailable_even_if_rules_are_right`). **Scored run with the model: not yet possible** (see below) |
| 2 | Operational dashboard (error rate, call volume, p95 latency) with one alarm | [`ops/grafana/dashboards/claimsense-ops.json`](../../ops/grafana/dashboards/claimsense-ops.json), alarm [`ops/prometheus/alerts.yml`](../../ops/prometheus/alerts.yml), AWS [`infra/aws/observability.yaml`](../../infra/aws/observability.yaml), metrics [`src/claimsense/observability/`](../../src/claimsense/observability/) | `promtool test rules`: alarm fires on a 5xx spike, stays quiet on low traffic, never pages on 403. Live data from the drill: [`incident-drill/dashboard-during-drill.png`](incident-drill/dashboard-during-drill.png). CI job `ops-drill` checks Grafana provisioned the dashboard. `cfn-lint` clean |
| 3 | Incident drill: deliberate regression, detection, rollback, one-page report with time to verified recovery | [`scripts/incident_drill.py`](../../scripts/incident_drill.py), [`ops/drill/bad-release.yml`](../../ops/drill/bad-release.yml) | [`incident-drill/incident-report.md`](incident-drill/incident-report.md): detected by the real alarm in **38 s**, verified recovery in **93 s**. Re-run in CI (`ops-drill`) on every change |
| 4 | Runbook: add a user, roll back a deployment, escalate a flagged claim manually, update the policy corpus | [`docs/runbook.md`](../runbook.md), helpers [`scripts/add_user.py`](../../scripts/add_user.py), [`scripts/escalate_claim.py`](../../scripts/escalate_claim.py), [`scripts/update_corpus.py`](../../scripts/update_corpus.py) | 12 tests in `tests/test_runbook_tools.py`; rollback rehearsed by the drill; manual escalation run against the live stack (override confirmed as REFER_SIU, replay 409, supervisor 403) |
| 5 | Client presentation with a live demonstration | [Deck](https://claude.ai/artifact/S9rnoveiR5jt1EqH6TKaqs), run sheet [`client-presentation.md`](client-presentation.md), [`scripts/demo.py`](../../scripts/demo.py) | [`demo/demo-transcript.md`](demo/demo-transcript.md): 10 of 10 steps passed against the running stack |
| 6 | Handover pack consolidating all engagement artefacts | [`docs/handover/README.md`](../handover/README.md) | Index of every artefact from Milestone 1 to 5, success-criteria status, risk outcomes, secrets inventory, ownership checklist |
| — | Architectural decisions | [`DECISIONS.md`](../../DECISIONS.md) ADR-026 to ADR-029 | |

## Quick start

```bash
make up && make ops-up      # stack + Prometheus (:9090) + Grafana (:3000, "ClaimSense: operations")
make demo                   # the live demonstration (add --pause when presenting)
make drill                  # the incident drill, report in reports/incident-drill/
make build-evals            # regenerate and validate the 150 cases
make eval                   # the gate against the real model (needs OPENAI_API_KEY)
```

## What is not yet evidenced, and why

| Item | Status | What closes it |
|---|---|---|
| **"The gate passes with the model required"** | The gate is built to require the model: it fails closed without `OPENAI_API_KEY` (exit 2) and fails if more than 5% of decisions fall back. No scored run exists yet, because the repository has no `OPENAI_API_KEY` secret: CI's `eval-gate` job fails closed on every run, as designed. | Add the `OPENAI_API_KEY` repository secret and re-run CI. Expect some prompt tuning, especially for the five subtle injection phrasings the code detector does not catch. |
| Grafana screenshot | The build workspace could not download Grafana, so there is no screenshot here. CI's `ops-drill` job confirmed that Grafana 11.3 provisioned **"ClaimSense: operations" with 8 panels** and that Prometheus loaded the alarm ([run](https://github.com/prasannakoppolu/claimsense-ai/actions/runs/51710630180/job/159853906248)). The drill snapshot is drawn from the same Prometheus queries. | Run `make ops-up` and open http://localhost:3000. |
| Drill in Docker Compose mode | **Evidenced in CI.** The `ops-drill` job ran `--mode compose` on PR #7: detected in **34 s**, verified recovery in **88 s** (smoke 8/8, alarm resolved). Its report is the `incident-drill-report` artifact ([run](https://github.com/prasannakoppolu/claimsense-ai/actions/runs/51710630180/job/159853906248)). The committed report is the processes-mode run (38 s / 93 s). | — |
| AWS dashboard and alarm | Template written and linted, not deployed (no AWS account connected). | `aws cloudformation deploy --template-file infra/aws/observability.yaml …` with the ALB and target group names. |

## Checks run for this milestone

See the pull request description for the exact output. Summary: `ruff check` and `ruff format --check` clean; `validate_evals.py` PASS; full `pytest` green; `promtool check config`, `check rules` and `test rules` SUCCESS; `cfn-lint` clean; `actionlint` clean; `docker compose config` valid.
