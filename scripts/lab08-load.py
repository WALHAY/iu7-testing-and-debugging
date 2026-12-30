#!/usr/bin/env python3
"""Run Lab 4 soak or stress workloads against the Lab 8 WireMock integration."""

import argparse
import base64
import json
import os
import signal
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "observability"))
from run import docker, http, save, sessions, wait_for_app, workloads
from report import summary


NORMAL_VUS = 10
MEASURED_PHASES = {"steady", "baseline", "overload", "recovery"}


def phase_results(path, workload):
    seconds = {phase["name"]: phase["seconds"] for phase in workload["phases"]
               if phase["name"] in MEASURED_PHASES}
    samples = {phase: [] for phase in seconds}
    with path.open() as stream:
        for line in stream:
            item = json.loads(line)
            if item.get("type") == "Point" and item.get("metric") == "operation_latency":
                point = item["data"]
                if point["tags"]["phase"] in samples:
                    samples[point["tags"]["phase"]].append(point)
    results = {}
    for phase, points in samples.items():
        catalog = [point for point in points if point["tags"]["operation"] == "modrinth"]
        results[phase] = {
            name: dict(
                latency_ms=summary([point["value"] for point in sample]),
                requests=len(sample),
                unexpected_failures=sum(point["tags"]["outcome"] == "failure" for point in sample),
                requests_per_second=round(len(sample) / seconds[phase], 3),
            )
            for name, sample in (("all", points), ("modrinth", catalog))
        }
    return results


def run(workload, output):
    started = datetime.now(timezone.utc)
    project = "lab08-" + uuid.uuid4().hex[:12]
    folder = output.resolve() / (started.strftime("%Y%m%d-%H%M%S") + "-" + project)
    folder.mkdir(parents=True)
    save(folder / "plan.json", workload)
    env = dict(os.environ, JWT_SECRET=base64.b64encode(os.urandom(48)).decode(),
               DB_NAME="production", DB_USER="username", DB_PASSWORD="password",
               E2E_PORT="127.0.0.1:0", S3_PORT="127.0.0.1:0", REDIS_PORT="127.0.0.1:0",
               POSTGRES_PORT="127.0.0.1:0", MAILPIT_PORT="0", PUBLIC_BASE_URL="http://app:8080",
               SECURITY_AUTHENTICATION_SOURCE_REQUEST_LIMIT="10000",
               SECURITY_AUTHENTICATION_MAIL_REQUEST_LIMIT="10000",
               MODRINTH_BASE_URL="http://modrinth-mock:8080")

    def compose(*args, **kwargs):
        return docker("compose", "-p", project, "-f", ROOT / "docker/docker-compose.yaml",
                      "-f", ROOT / "docker/compose.lab08.yaml", "--profile", "e2e",
                      "--profile", "lab08-mock", *args, env=env, **kwargs)

    scenario = workload["name"]
    max_vus = max(phase["vus"] for phase in workload["phases"])
    print(f"Lab 8 {scenario} results: {folder}", flush=True)
    try:
        with (folder / "startup.log").open("w") as log:
            compose("up", "-d", "--build", "app", "modrinth-mock", stdout=log, stderr=subprocess.STDOUT)
        wait_for_app(compose)
        port = compose("port", "app", "8080", capture_output=True).stdout.strip().rsplit(":", 1)[1]
        slug, title = ("create", "Create (WireMock)") if scenario == "stress" else ("sodium", "Sodium (WireMock)")
        catalog = http(f"http://127.0.0.1:{port}/api/v1", f"/integrations/modrinth/projects/{slug}")
        if catalog["title"] != title:
            raise RuntimeError("The application did not return the WireMock fixture")
        workloads.seed(compose, max_vus)
        save(folder / "sessions.json", sessions(compose, max_vus))
        k6_failure = None
        with (folder / "k6.log").open("w") as log:
            try:
                docker("run", "--rm", "--name", project + "-k6", "--network", project + "_mynetwork",
                       "--user", f"{os.getuid()}:{os.getgid()}",
                       "-v", f"{folder}:/results", "-v", f'{ROOT / "loadtests/scenarios.js"}:/scripts/scenarios.js:ro',
                       "-e", f"PLAN={json.dumps(workload)}", "-e", "SESSIONS_FILE=/results/sessions.json",
                       "-e", "LAB08_MODRINTH_MOCK=true", "grafana/k6:1.3.0",
                       "run", "--out", "json=/results/requests.json", "/scripts/scenarios.js",
                       stdout=log, stderr=subprocess.STDOUT)
            except subprocess.CalledProcessError as error:
                if not (folder / "requests.json").is_file():
                    raise
                k6_failure = error
        measured = phase_results(folder / "requests.json", workload)
        save(folder / "summary.json", dict(started_utc=started.isoformat(), plan=workload,
                                          mock_response=catalog, **measured))
        print(json.dumps(measured, indent=2), flush=True)
        if k6_failure is not None:
            raise k6_failure
    except Exception:
        with (folder / "compose.log").open("w") as log:
            compose("logs", "--no-color", "--tail", "100", "app", "modrinth-mock",
                    stdout=log, stderr=subprocess.STDOUT)
        raise
    finally:
        (folder / "sessions.json").unlink(missing_ok=True)
        subprocess.run(["docker", "rm", "-f", project + "-k6"], capture_output=True)
        compose("down", "--volumes")


def interrupted(signum, frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=("soak", "stress"), default="soak")
    parser.add_argument("--steady-seconds", type=workloads.positive, default=1800)
    parser.add_argument("--stress-vus", type=workloads.positive, default=30)
    parser.add_argument("--scale", type=float, default=1, help="Multiply phase durations for a shorter run")
    parser.add_argument("--output", type=Path, default=ROOT / "build/lab08")
    args = parser.parse_args()
    if not 0 < args.scale < float("inf"):
        parser.error("scale must be positive and finite")
    if args.scenario == "stress" and args.stress_vus <= NORMAL_VUS:
        parser.error(f"stress-vus must exceed {NORMAL_VUS}")
    signal.signal(signal.SIGTERM, interrupted)
    workload = workloads.plan(
        args.scenario, argparse.Namespace(scale=args.scale, normal_vus=NORMAL_VUS,
                                         soak_seconds=args.steady_seconds, stress_vus=args.stress_vus,
                                         think_seconds=1, sla_ms=1000))
    run(workload, args.output)
