#!/usr/bin/env python3
"""Incident drill: deliberate regression → detection by the alarm → rollback → verified recovery.

The regression is a realistic bad release: release 0.5.1-bad ships the co-pilot API with a
rotated service-token secret that the data access boundary does not share (configuration
drift). Liveness checks still pass, but every decision fails with 503. Nothing in the code is
"broken on purpose"; the drill exercises the real failure path, the real alarm
(ops/prometheus/alerts.yml, evaluated by a real Prometheus) and the real rollback procedure
(docs/runbook.md §2).

Timeline recorded (UTC):
    T0 baseline healthy · T1 bad release deployed · T2 alarm FIRING (detected)
    T3 rollback started · T4 previous release running · T5 verified recovery
    (smoke checks pass AND the alarm has resolved)

Modes:
    --mode processes   start data-access, api and Prometheus as local processes (no Docker needed)
    --mode compose     use `docker compose --profile ops` (images must exist: `make up` first)

Writes <out>/incident-report.md (one page), <out>/drill-timeline.json and, if matplotlib is
installed, <out>/dashboard-during-drill.png.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.config import Settings  # noqa: E402
from claimsense.security.tokens import mint_user_token  # noqa: E402

GOOD, BAD = "0.5.0", "0.5.1-bad"
ALERT = "ClaimSenseHighErrorRate"
API, BOUNDARY, PROM = "http://localhost:8000", "http://localhost:8001", "http://localhost:9090"


def now() -> datetime:
    return datetime.now(UTC)


def http(method: str, url: str, headers: dict | None = None, timeout: float = 30) -> int:
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0  # connection refused / reset


def prom_query(expr: str) -> list[dict]:
    url = f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())["data"]["result"]


def alert_state() -> str:
    try:
        with urllib.request.urlopen(f"{PROM}/api/v1/alerts", timeout=10) as r:
            alerts = json.loads(r.read())["data"]["alerts"]
    except OSError:
        return "unknown"
    states = {a["state"] for a in alerts if a["labels"].get("alertname") == ALERT}
    return "firing" if "firing" in states else "pending" if "pending" in states else "inactive"


def wait_for(predicate, timeout: float, every: float = 1.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(every)
    return False


# ---------------------------------------------------------------------------- traffic


@dataclass
class Traffic:
    """Steady synthetic adjuster traffic (~4 req/s): decisions, claim lists and refused probes."""

    settings: Settings
    statuses: list[tuple[float, int]] = field(default_factory=list)
    _stop: threading.Event = field(default_factory=threading.Event)

    def start(self) -> None:
        users = {u["user_id"]: u for u in json.loads((ROOT / "data/synthetic/users.json").read_text())}
        claims = [json.loads(line) for line in (ROOT / "data/synthetic/claims.jsonl").read_text().splitlines() if line]
        mine = [c["claim_id"] for c in claims if c["assigned_adjuster"] == "ADJ-101"][:12]

        def token(uid: str) -> str:
            u = users[uid]
            return mint_user_token(u["user_id"], u["role"], u["regions"], self.settings, ttl_minutes=120)

        own, other = {"Authorization": f"Bearer {token('ADJ-101')}"}, {"Authorization": f"Bearer {token('ADJ-202')}"}

        def loop() -> None:
            i = 0
            while not self._stop.is_set():
                claim = mine[i % len(mine)]
                kind = i % 4
                if kind in (0, 1):
                    status = http("POST", f"{API}/claims/{claim}/decision", own)
                elif kind == 2:
                    status = http("GET", f"{API}/claims", own)
                else:
                    status = http("POST", f"{API}/claims/{claim}/decision", other)  # refused by design (403)
                self.statuses.append((time.time(), status))
                i += 1
                self._stop.wait(0.25)

        threading.Thread(target=loop, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def between(self, start: datetime, end: datetime) -> Counter:
        a, b = start.timestamp(), end.timestamp()
        return Counter(s for t, s in self.statuses if a <= t <= b)


# ---------------------------------------------------------------------- deployments


class ProcessStack:
    """data-access, api and Prometheus as local processes. 'Deploying' restarts the api process."""

    def __init__(self, prometheus_bin: Path, settings: Settings) -> None:
        self.prometheus_bin = prometheus_bin
        self.settings = settings
        self.tmp = Path(tempfile.mkdtemp(prefix="claimsense-drill-"))
        self.procs: dict[str, subprocess.Popen] = {}

    def _env(self, **overrides: str) -> dict:
        env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
        env.update(
            PYTHONPATH=str(ROOT / "src"),
            CLAIMSENSE_JWT_SECRET=self.settings.jwt_secret,
            CLAIMSENSE_SERVICE_JWT_SECRET=self.settings.service_jwt_secret,
            CLAIMSENSE_METRICS_TOKEN=self.settings.metrics_token,
        )
        env.update(overrides)  # a release's own settings win over the defaults
        return env

    def _spawn(self, name: str, cmd: list[str], env: dict) -> None:
        log = open(self.tmp / f"{name}.log", "ab")  # noqa: SIM115 - closed with the process
        self.procs[name] = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)

    def start(self) -> None:
        self._spawn(
            "data-access",
            [sys.executable, "-m", "claimsense.serve"],
            self._env(CLAIMSENSE_SERVICE="data-access", PORT="8001"),
        )
        self.deploy(GOOD)
        token = self.tmp / "metrics-token"
        token.write_text(self.settings.metrics_token)
        config = (ROOT / "ops/prometheus/prometheus.yml").read_text()
        config = (
            config.replace("/etc/prometheus/alerts.yml", str(ROOT / "ops/prometheus/alerts.yml"))
            .replace("/etc/prometheus/metrics-token", str(token))
            .replace("api:8000", "localhost:8000")
            .replace("data-access:8001", "localhost:8001")
        )
        (self.tmp / "prometheus.yml").write_text(config)
        self._spawn(
            "prometheus",
            [
                str(self.prometheus_bin),
                f"--config.file={self.tmp / 'prometheus.yml'}",
                f"--storage.tsdb.path={self.tmp / 'tsdb'}",
                "--web.listen-address=:9090",
            ],
            os.environ.copy(),
        )

    def deploy(self, release: str) -> None:
        if "api" in self.procs:
            self.procs["api"].terminate()
            self.procs["api"].wait(timeout=15)
        extra = {
            "CLAIMSENSE_SERVICE": "api",
            "PORT": "8000",
            "CLAIMSENSE_DATA_ACCESS_URL": BOUNDARY,
            "CLAIMSENSE_RELEASE": release,
        }
        if release == BAD:  # the regression: secret rotated on the api only
            extra["CLAIMSENSE_SERVICE_JWT_SECRET"] = "rotated-secret-that-the-boundary-does-not-know"
        self._spawn("api", [sys.executable, "-m", "claimsense.serve"], self._env(**extra))
        wait_for(lambda: http("GET", f"{API}/healthz", timeout=2) == 200, timeout=30, every=0.5)

    def stop(self) -> None:
        for p in self.procs.values():
            p.terminate()
        for p in self.procs.values():
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(self.tmp, ignore_errors=True)


class ComposeStack:
    """docker compose with the ops profile. 'Deploying' recreates the api service (runbook §2)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base = ["docker", "compose", "--profile", "ops"]

    def _run(self, *args: str, env: dict | None = None) -> None:
        subprocess.run([*self.base, *args], check=True, cwd=ROOT, env={**os.environ, **(env or {})})

    def start(self) -> None:
        (ROOT / "var/audit").mkdir(parents=True, exist_ok=True)
        os.chmod(ROOT / "var/audit", 0o777)
        self._run("up", "--detach", "--no-build", "--wait")

    def deploy(self, release: str) -> None:
        env = {"CLAIMSENSE_RELEASE": release}
        files = ["-f", "docker-compose.yml"] + (["-f", "ops/drill/bad-release.yml"] if release == BAD else [])
        subprocess.run(
            [
                "docker",
                "compose",
                *files,
                "--profile",
                "ops",
                "up",
                "--detach",
                "--no-build",
                "--no-deps",
                "--force-recreate",
                "--wait",
                "api",
            ],
            check=True,
            cwd=ROOT,
            env={**os.environ, **env},
        )

    def stop(self) -> None:
        self._run("--profile", "ops", "stop")


# ------------------------------------------------------------------------------- drill


def smoke_ok() -> bool:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/smoke_test.py"), "--base-url", API, "--data-access-url", BOUNDARY],
        capture_output=True,
        text=True,
        env={k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"},
    )
    return result.returncode == 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["processes", "compose"], default="processes")
    ap.add_argument("--prometheus-bin", type=Path, default=Path(shutil.which("prometheus") or "prometheus"))
    ap.add_argument("--out", type=Path, default=ROOT / "reports" / "incident-drill")
    ap.add_argument("--operator", default="drill operator (on-call)")
    args = ap.parse_args()

    settings = Settings.from_env()
    stack = ProcessStack(args.prometheus_bin, settings) if args.mode == "processes" else ComposeStack(settings)
    traffic = Traffic(settings)
    events: dict[str, str] = {}
    mark = lambda name: events.setdefault(name, now().isoformat())  # noqa: E731

    try:
        print(f"Starting stack (release {GOOD})…")
        stack.start()
        assert wait_for(lambda: http("GET", f"{PROM}/-/ready", timeout=2) == 200, timeout=60), "Prometheus not ready"
        traffic.start()
        assert wait_for(lambda: bool(prom_query("claimsense:http_requests:rate1m")), timeout=90), "no metrics yet"
        assert smoke_ok(), "baseline smoke test failed"
        time.sleep(20)
        assert alert_state() == "inactive", "alarm not quiet at baseline"
        mark("T0_baseline_healthy")
        print(f"T0 baseline healthy; deploying bad release {BAD}…")

        stack.deploy(BAD)
        mark("T1_bad_release_deployed")
        healthz_after_bad = http("GET", f"{API}/healthz")
        print(f"T1 deployed (liveness still {healthz_after_bad}); waiting for the alarm…")

        assert wait_for(lambda: alert_state() == "firing", timeout=300), "alarm did not fire"
        mark("T2_alarm_firing")
        print(f"T2 ALARM FIRING. Following runbook §2: roll back to {GOOD}…")

        mark("T3_rollback_started")
        stack.deploy(GOOD)
        mark("T4_previous_release_running")
        print("T4 previous release running; verifying recovery…")

        assert wait_for(smoke_ok, timeout=120, every=3), "smoke test did not recover"
        events["smoke_passed_after_rollback"] = now().isoformat()
        assert wait_for(lambda: alert_state() == "inactive", timeout=300), "alarm did not resolve"
        mark("T5_verified_recovery")
        print("T5 verified recovery (smoke 8/8 and alarm resolved).")
        time.sleep(10)
    finally:
        traffic.stop()
        snapshot = None
        try:
            snapshot = render_snapshot(events, args.out)
        except Exception as exc:  # the report still gets written
            print(f"(dashboard snapshot skipped: {exc})")
        stack.stop()

    report = build_report(events, traffic, healthz_after_bad, args, snapshot)
    print(
        f"\nTime to detect: {report['time_to_detect_s']} s · time to verified recovery: "
        f"{report['time_to_verified_recovery_s']} s\nReport: {args.out}/incident-report.md"
    )
    return 0


def _seconds(events: dict, a: str, b: str) -> int:
    return round((datetime.fromisoformat(events[b]) - datetime.fromisoformat(events[a])).total_seconds())


def build_report(events: dict, traffic: Traffic, healthz_after_bad: int, args, snapshot: Path | None) -> dict:
    t = {k: datetime.fromisoformat(v) for k, v in events.items()}
    during = traffic.between(t["T1_bad_release_deployed"], t["T4_previous_release_running"])
    total = sum(during.values())
    failed = sum(n for s, n in during.items() if s >= 500 or s == 0)
    summary = {
        "drill": "bad release 0.5.1-bad (service-token secret drift) → rollback to 0.5.0",
        "mode": args.mode,
        "events_utc": events,
        "time_to_detect_s": _seconds(events, "T1_bad_release_deployed", "T2_alarm_firing"),
        "time_to_rollback_s": _seconds(events, "T2_alarm_firing", "T4_previous_release_running"),
        "time_to_verified_recovery_s": _seconds(events, "T1_bad_release_deployed", "T5_verified_recovery"),
        "time_from_detection_to_verified_recovery_s": _seconds(events, "T2_alarm_firing", "T5_verified_recovery"),
        "requests_during_incident": total,
        "requests_failed_during_incident": failed,
        "status_counts_during_incident": {str(k): v for k, v in sorted(during.items())},
        "liveness_during_incident": healthz_after_bad,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "drill-timeline.json").write_text(json.dumps(summary, indent=2) + "\n")
    (args.out / "incident-report.md").write_text(render_report(summary, args.operator, snapshot))
    return summary


def render_report(s: dict, operator: str, snapshot: Path | None) -> str:
    e = s["events_utc"]
    hm = lambda k: e[k][11:19]  # noqa: E731
    img = f"\n![Dashboard during the drill]({snapshot.name})\n" if snapshot else ""
    return f"""# Incident report: INC-DRILL-001 (deliberate regression)

| | |
|---|---|
| **Date** | {e["T0_baseline_healthy"][:10]} · drill run in `{s["mode"]}` mode by {operator} |
| **Severity** | SEV-2 (decisions unavailable; no data exposure, no wrong decisions) |
| **Detected by** | Alarm `ClaimSenseHighErrorRate` (ops/prometheus/alerts.yml), not by a user |
| **Time to detect** | **{s["time_to_detect_s"]} s** (bad release → alarm firing) |
| **Time to verified recovery** | **{s["time_to_verified_recovery_s"]} s** (bad release → smoke checks pass and alarm resolved) |
| **Impact** | {s["requests_failed_during_incident"]} of {s["requests_during_incident"]} requests failed (5xx) between deploy and rollback |

## What happened
Release `0.5.1-bad` was deployed to the co-pilot API with a rotated service-token secret that the data access
boundary does not share. The boundary correctly refused every call from the API (`401`, audited as `AUTHENTICATE
DENIED`), so the API answered decisions with `503 UPSTREAM_UNAVAILABLE`. Liveness checks kept passing (`/healthz`
returned {s["liveness_during_incident"]}), so the orchestrator saw nothing wrong: only the error-rate alarm caught it.
No claim data was exposed and no decision was produced from partial data: the failure was closed, as designed.

## Timeline (UTC)
| Time | Event |
|---|---|
| {hm("T0_baseline_healthy")} | T0: baseline healthy on release 0.5.0 under steady traffic (~4 req/s); alarm inactive |
| {hm("T1_bad_release_deployed")} | T1: release 0.5.1-bad deployed to the API |
| {hm("T2_alarm_firing")} | T2: `ClaimSenseHighErrorRate` FIRING (> 5% 5xx for 30 s) |
| {hm("T3_rollback_started")} | T3: rollback started (runbook §2). In the drill the script starts it the moment the alarm fires; a human on-call adds their response time here |
| {hm("T4_previous_release_running")} | T4: release 0.5.0 running again (`--force-recreate`, health check passed) |
| {hm("smoke_passed_after_rollback")} | Smoke test 8/8 passes against the rolled-back stack |
| {hm("T5_verified_recovery")} | T5: alarm resolved: **verified recovery** |

Status codes between T1 and T4: `{json.dumps(s["status_counts_during_incident"])}`. 403s are refusals by design; `0` is a connection refused while the API process restarted.
{img}
## Root cause and contributing factors
1. **Root cause:** the service-token secret was changed for one service only. The two secrets must change together.
2. **Contributing:** liveness (`/healthz`) does not check the boundary, so the orchestrator kept routing traffic.

## Actions
| # | Action | Owner | Status |
|---|---|---|---|
| 1 | Rotate the service secret in one Secrets Manager entry read by both services, never per service (runbook §2 note) | Platform | Open |
| 2 | Add a readiness check that calls the boundary with a service token, so a bad release fails its deployment health check | FDE | Open |
| 3 | Keep the drill in CI (`make drill`) so the alarm path stays proven | FDE | Done |

_Generated by `scripts/incident_drill.py`; raw timeline in `drill-timeline.json`._
"""


def render_snapshot(events: dict, out: Path) -> Path | None:
    """Plot the dashboard's signals from Prometheus for the drill window."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    start = datetime.fromisoformat(events["T0_baseline_healthy"]).timestamp() - 60
    end = time.time()
    queries = {
        "Error rate, co-pilot API (5xx share)": 'claimsense:http_error_ratio:rate1m{service="copilot-api"}',
        "Call volume, all services (req/s)": "sum(claimsense:http_requests:rate1m)",
        "p95 latency, co-pilot API (s)": 'claimsense:http_latency_p95_seconds:1m{service="copilot-api"}',
        "Alarm ClaimSenseHighErrorRate (1 = firing)": f'max(ALERTS{{alertname="{ALERT}",alertstate="firing"}}) or vector(0)',
    }
    fig, axes = plt.subplots(len(queries), 1, figsize=(10, 9), sharex=True)
    for ax, (title, expr) in zip(axes, queries.items(), strict=True):
        url = f"{PROM}/api/v1/query_range?" + urllib.parse.urlencode(
            {"query": expr, "start": start, "end": end, "step": 5}
        )
        with urllib.request.urlopen(url, timeout=10) as r:
            series = json.loads(r.read())["data"]["result"]
        for s in series:
            xs = [datetime.fromtimestamp(float(t), UTC) for t, _ in s["values"]]
            ys = [float(v) for _, v in s["values"]]
            ax.plot(xs, ys, linewidth=1.8, color="#c0392b" if "Error" in title or "Alarm" in title else "#1a5fb4")
        if "Error rate" in title:
            ax.axhline(0.05, color="#999", linestyle="--", linewidth=1)
            ax.text(0.005, 0.07, "alarm threshold 5%", transform=ax.get_yaxis_transform(), fontsize=8, color="#666")
        ax.set_title(title, fontsize=10, loc="left")
        ax.grid(alpha=0.3)
        markers = (
            ("T1_bad_release_deployed", "bad release"),
            ("T2_alarm_firing", "alarm fires"),
            ("T4_previous_release_running", "rolled back"),
            ("T5_verified_recovery", "recovered"),
        )
        for row, (key, label) in enumerate(markers):
            if key in events:
                ax.axvline(datetime.fromisoformat(events[key]), color="#444", linestyle=":", linewidth=1)
                if ax is axes[0]:  # stagger labels so close events stay readable
                    ax.text(
                        datetime.fromisoformat(events[key]),
                        0.97 - 0.13 * row,
                        f" {label}",
                        fontsize=8,
                        va="top",
                        color="#333",
                        transform=ax.get_xaxis_transform(),
                    )
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
    fig.suptitle("ClaimSense: operations dashboard signals during INC-DRILL-001", fontsize=12)
    fig.tight_layout()
    out.mkdir(parents=True, exist_ok=True)
    path = out / "dashboard-during-drill.png"
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return path


if __name__ == "__main__":
    sys.exit(main())
