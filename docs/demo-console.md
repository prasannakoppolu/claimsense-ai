# Demo console

A browser UI for showing ClaimSense to the team. It runs **over the real stack**: every outcome, citation, refusal and audit record on screen comes from the co-pilot API and the data access boundary. The console itself adds no business logic (ADR-030).

![A code rule denies a claim that was approved in the past on a lapsed policy](demo-console/1-code-rule-lapsed-policy.png)

## Run it

| Dataset | Start the stack | Start the console | Open |
|---|---|---|---|
| Client sample (`data/client_sample`, the client's CSVs) | `make up-client` | `make ui-client` | http://localhost:8080 |
| Generated synthetic set (`data/synthetic`) | `make up` | `make ui` | http://localhost:8080 |

Or run the console as a container next to the stack: `make ui-up` (compose profile `demo`; it serves the same dataset as the stack, so set `CLAIMSENSE_DATASET=client_sample` for the client sample). For the operations links, also run `make ops-up` (Grafana on :3000, Prometheus on :9090).

Set `OPENAI_API_KEY` in `.env` to see model verdicts. Without it, claims that need judgment show the labelled fallback (ESCALATE, "model unavailable"). That's useful to show in itself: the system says it couldn't decide rather than guessing.

## What's on screen

| Area | What it shows | What to point out |
|---|---|---|
| **Signed in as** (top right) | Personas from the dataset's `users.json`, plus "No sign-in" | Switching persona changes what the services allow, not what the page hides |
| **Demo tour** (left) | One-click steps that drive the real services | Each step is a real request; the "Behind the scenes" drawer lists it |
| **Claim queue** | `GET /claims` as the persona | An adjuster sees only their own claims; an auditor gets 403 |
| **Claim file** (middle) | Claim, policy and documents read **through the boundary** as the persona | Documents are marked untrusted; the past status is "context only, not shown to the agents"; liability-only cover shows "no collision · no comprehensive" |
| **First decision** (right) | Outcome, basis (model verdict, code rule or fallback), the deciding rule and clause, the past status, facts computed in code, each agent's verdict, cited clauses and quoted evidence | Click a quote to jump to it in the document. Cited clauses are bold among the clauses retrieved in that run |
| **Licensed adjuster decides** | Confirm or override (an override needs a reason); "Send the same request again" | Only the assigned adjuster can confirm; a retry with the same Idempotency-Key is replayed, not recorded twice |
| **Operations** | Request count, share of 5xx (alarm at 5%), refusals, decisions by basis | Refusals are counted separately and never count as errors |
| **Behind the scenes** (bottom drawer) | Every request with persona, status, latency and correlation ID; **Trace as auditor** opens the audit trail for that request | The refusal is in the hash-chained audit trail, read by the auditor persona |

## The guided tour (client sample)

1. **Sign in as alice**: six claims, all hers.
2. **CLM-2024-2530 as david**: approved in the past, but the policy expired a year before the loss. DENY by code rule (PM-1.2), no model call.
3. **CLM-2024-2019 as david**: hail on a liability-only policy. DENY by code rule (PM-2.2), no model call.
4. **CLM-2024-1800 as alice**: a normal collision, with a model verdict with checked citations, or the labelled fallback.
5. **Confirm it** as alice, then send the same request again: the second one is replayed.
6. **bob asks for the same claim**: 403 from the boundary (claim file) and from the API (decision), with no claim data.
7. **No sign-in**: 401.
8. **Trace the refusal as grace** (auditor): the DENIED record, with user, action, resource and hash.
9. **Operations**: the counters behind the dashboard and the alarm.

The tour is defined per dataset in `data/<dataset>/demo_tour.json`; without that file, the console picks claims the way `scripts/demo.py` does.

![Refused at both layers, then traced by the auditor](demo-console/3-refusal-and-audit-trace.png)

## On AWS: real sign-in

Deployed with `scripts/aws/deploy.sh` (see [`aws-deployment.md`](aws-deployment.md)), the console runs with `CLAIMSENSE_UI_AUTH=cognito`:

- **Sign in** sends you to Cognito's hosted sign-in page and brings you back signed in. The dropdown then shows only you, plus "Send no token" for the 401.
- To act as someone else, sign out and sign in as them. Tour steps that need a different user tell you who.
- Your token stays on the server; the browser only holds a session cookie (ADR-033).

![The console on AWS before sign-in](demo-console/4-cognito-signed-out.png)

## Local: how persona sign-in works, and why it's safe for a demo only

Production users sign in through Cognito (ADR-016). The console stands in for that: it mints a short-lived **development** user token for the chosen persona, server-side, exactly as the tests and `scripts/demo.py` do. The token never reaches the browser. To keep it out of real environments:

- it binds to `127.0.0.1` unless told otherwise;
- it refuses to start unless the JWT secret is the development default, or `CLAIMSENSE_DEMO_UI=1` is set (only the compose `demo` profile sets it);
- it has no route on the API itself, and it isn't the image's default command;
- it forwards only four API routes (`GET /claims`, `POST …/decision`, `POST …/adjuster-decision`, `GET /audit`); anything else is a 404;
- all text from the services, and document text above all, is escaped before it's shown.

Code: `src/claimsense/demo_ui/` (server and static page). Tests: `tests/test_demo_ui.py`, which runs the console against the real API and boundary apps in process.
