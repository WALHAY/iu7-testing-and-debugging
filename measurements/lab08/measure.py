#!/usr/bin/env python3
"""Run the standard Lab 8 workloads and sample Docker CPU and RAM."""

import argparse
import base64
import hashlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "observability"))
from grafana_data import origin
from monitor import wait_for_samples
from results import resource_summary
from run import docker, http, save, sessions, wait_for_app, wait_for_k6, workloads

spec = importlib.util.spec_from_file_location("lab08_load", ROOT / "scripts/lab08-load.py")
lab08_load = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab08_load)

SERVICES = ("app", "postgres", "redis", "seaweedfs", "mailpit", "modrinth-mock")


def summarize(folder, plan, start):
    result = lab08_load.phase_results(folder / "requests.json", plan)
    resource_rows = defaultdict(list)
    for line in (folder / "resources.jsonl").read_text().splitlines():
        row = json.loads(line)
        resource_rows[row["component"]].append(row)
    elapsed = 0
    for phase in plan["phases"]:
        duration = phase["seconds"]
        if phase["name"] in result:
            summary = result[phase["name"]]
            summary["resources"] = {
                name: resource_summary(rows, start + elapsed, start + elapsed + duration)
                for name, rows in resource_rows.items()
            }
            requests = summary["all"]["requests"]
            for resource in summary["resources"].values():
                for metric in ("mean", "peak"):
                    in_mib = resource.pop(f"{metric}_ram_mib")
                    in_bytes = None if in_mib is None else in_mib * 2**20
                    resource[f"{metric}_ram_mb"] = None if in_bytes is None else in_bytes / 10**6
                    resource[f"{metric}_ram_gb"] = None if in_bytes is None else in_bytes / 10**9
                resource["cpu_seconds_per_1000_operations"] = (
                    1000 * resource["cpu_seconds"] / requests if requests else None
                )
        elapsed += duration
    return result


def measure(folder, plan, jar, image):
    folder.mkdir()
    project = "lab08-metrics-" + uuid.uuid4().hex[:10]
    k6_name = project + "-k6"
    duration = sum(phase["seconds"] for phase in plan["phases"])
    save(folder / "plan.json", plan)
    services = {name: {"logging": {"driver": "none"}} for name in SERVICES}
    services["app"].update(image=image, volumes=[f"{jar}:/app/app.jar:ro"])
    override = folder / "compose.json"
    save(override, {"services": services})
    env = dict(os.environ, JWT_SECRET=base64.b64encode(os.urandom(48)).decode(),
               DB_NAME="production", DB_USER="username", DB_PASSWORD="password",
               E2E_PORT="127.0.0.1:0", S3_PORT="127.0.0.1:0", REDIS_PORT="127.0.0.1:0",
               POSTGRES_PORT="127.0.0.1:0", MAILPIT_PORT="0", PUBLIC_BASE_URL="http://app:8080",
               SECURITY_AUTHENTICATION_SOURCE_REQUEST_LIMIT="10000",
               SECURITY_AUTHENTICATION_MAIL_REQUEST_LIMIT="10000",
               MODRINTH_BASE_URL="http://modrinth-mock:8080")

    def compose(*args, **kwargs):
        return docker("compose", "-p", project, "-f", ROOT / "docker/docker-compose.yaml",
                      "-f", ROOT / "docker/compose.lab08.yaml", "-f", override,
                      "--profile", "e2e", "--profile", "lab08-mock", *args, env=env, **kwargs)

    record = dict(scenario=plan["name"], plan=plan, project=project, seconds=duration,
                  tracing=False, container_logs=False, status="preparing")
    save(folder / "run.json", record)
    monitor = client = None
    resources = folder / "resources.jsonl"
    session_file = folder / "sessions.json"
    monitor_config = folder / "monitor-containers.json"
    try:
        compose("up", "-d", "--no-build", "--pull", "never", "app", "modrinth-mock",
                capture_output=True)
        wait_for_app(compose)
        port = compose("port", "app", "8080", capture_output=True).stdout.strip().rsplit(":", 1)[1]
        slug = "sodium" if plan["name"] == "soak" else "create"
        fixture = http(f"http://127.0.0.1:{port}/api/v1", f"/integrations/modrinth/projects/{slug}")
        if fixture["title"] != f"{slug.capitalize()} (WireMock)":
            raise RuntimeError("The application did not return the WireMock fixture")
        max_vus = max(phase["vus"] for phase in plan["phases"])
        workloads.seed(compose, max_vus)
        save(session_file, sessions(compose, max_vus))
        session_file.chmod(0o600)
        docker("create", "--name", k6_name, "--network", project + "_mynetwork",
               "--log-driver", "none", "--entrypoint", "/bin/sh",
               "--user", f"{os.getuid()}:{os.getgid()}",
               "-v", f"{folder}:/results", "-v", f"{session_file}:/sessions.json:ro",
               "-v", f'{ROOT / "loadtests/scenarios.js"}:/scripts/scenarios.js:ro',
               "-v", f'{ROOT / "observability/k6-hold.sh"}:/scripts/k6-hold.sh:ro',
               "-e", "SESSIONS_FILE=/sessions.json", "-e", "LAB08_MODRINTH_MOCK=true",
               "-e", f"PLAN={json.dumps(plan)}", "grafana/k6:1.3.0", "/scripts/k6-hold.sh",
               "k6", "run", "--quiet", "--out", "json=/results/requests.json", "/scripts/scenarios.js",
               capture_output=True)
        names = {name: compose("ps", "-q", name, capture_output=True).stdout.strip() for name in SERVICES}
        names["k6"] = k6_name
        record["images"] = {name: workloads.inspect("container", identifier)["Image"]
                            for name, identifier in names.items()}
        save(monitor_config, names)
        before = time.time()
        monitor = subprocess.Popen([sys.executable, str(ROOT / "observability/monitor.py"),
                                    str(monitor_config), str(resources)])
        wait_for_samples(monitor, resources, before, {*names, "monitor"})
        record["status"] = "measuring"
        save(folder / "run.json", record)
        print(f'{plan["name"]}: k6 started ({duration} s, {max_vus} peak VU)', flush=True)
        client = subprocess.Popen(["docker", "start", "--attach", k6_name],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        record["k6_exit_code"] = wait_for_k6(client, folder, duration + 45)
        start = origin(folder)
        wait_for_samples(monitor, resources, start + duration, {*names, "monitor"})
        monitor.terminate()
        if monitor.wait(timeout=20):
            raise RuntimeError("Docker resource sampling failed")
        (folder / "k6-release").touch()
        if client.wait(timeout=15) != record["k6_exit_code"]:
            raise RuntimeError("k6 container exit code differs from the measured run")
        record.update(start=start, end=start + duration, status="completed")
        save(folder / "summary.json", dict(plan=plan, **summarize(folder, plan, start)))
        print(f'{plan["name"]}: samples and summary saved at {folder}', flush=True)
    except BaseException as exc:
        record.update(status="failed", error=str(exc))
        raise
    finally:
        if monitor and monitor.poll() is None:
            monitor.terminate()
            monitor.wait(timeout=20)
        subprocess.run(["docker", "rm", "-f", k6_name], capture_output=True)
        if client and client.poll() is None:
            client.terminate()
            client.wait(timeout=15)
        session_file.unlink(missing_ok=True)
        for name in ("resources.ready", "resources.checkpoint.json", "monitor-containers.json",
                     "k6-release", "k6-exit-code"):
            (folder / name).unlink(missing_ok=True)
        save(folder / "run.json", record)
        compose("down", "--volumes", capture_output=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--normal-vus", type=workloads.positive, default=20)
    parser.add_argument("--soak-seconds", type=workloads.positive, default=80)
    args = parser.parse_args()

    directory = Path(__file__).resolve().parent
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    output = directory / f"experiment-{stamp}-{uuid.uuid4().hex[:6]}"
    output.mkdir()
    jar = ROOT / "build/libs/modweave-0.0.1.jar"
    image = f"modweave-lab08:{uuid.uuid4().hex[:12]}"
    subprocess.run([str(ROOT / "gradlew"), "bootJar"], cwd=ROOT, check=True)
    docker("build", "-f", ROOT / "docker/app/Dockerfile", "-t", image, ROOT)
    info = docker("info", "--format", "{{.NCPU}} CPU, {{.MemTotal}} bytes RAM", capture_output=True)
    save(output / "experiment.json", dict(
        git_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        docker=info.stdout.strip(), app_jar=str(jar), app_image=image,
        app_jar_sha256=hashlib.sha256(jar.read_bytes()).hexdigest(),
        source_sha256=workloads.source_hashes(), scenarios=["soak"],
        normal_vus=args.normal_vus, soak_seconds=args.soak_seconds,
    ))
    print(output, flush=True)
    plan = workloads.plan("soak", SimpleNamespace(
        scale=1, normal_vus=args.normal_vus, stress_vus=args.normal_vus + 10,
        soak_seconds=args.soak_seconds, think_seconds=1, sla_ms=1000,
    ))
    measure(output / "soak", plan, jar, image)


if __name__ == "__main__":
    def interrupt(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    main()
