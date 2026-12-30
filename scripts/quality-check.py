#!/usr/bin/env python3
"""The same Lab07 checks for a working tree, an index snapshot and GitLab CI."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path


LOG_CONTROL_CODES = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]"
)


def plain_log(log, start=0):
    with Path(log).open(encoding="utf-8", errors="replace") as stream:
        stream.seek(start)
        return LOG_CONTROL_CODES.sub("", stream.read())


def run(command, root, log, env=None):
    with Path(log).open("a", encoding="utf-8") as stream:
        start = stream.tell()
        stream.write("$ " + shlex.join([str(part) for part in command]) + "\n")
        stream.flush()
        try:
            code = subprocess.run(command, cwd=root, env=env, stdout=stream, stderr=subprocess.STDOUT).returncode
        except OSError as error:
            stream.write(str(error) + "\n")
            code = 127
    if code:
        print(f"Quality command failed with exit code {code}", file=sys.stderr)
        print(plain_log(log, start).rstrip(), file=sys.stderr)
    return code


def tools_python(root, log):
    if sys.version_info < (3, 9):
        raise RuntimeError("Python 3.9 or newer is required")
    requirements = Path(root) / "config/quality/requirements.txt"
    identity = hashlib.sha256(requirements.read_bytes() + sys.executable.encode()).hexdigest()[:16]
    cache = Path(os.environ.get("MODWEAVE_QUALITY_CACHE", str(
        Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "modweave/quality")))
    cache.mkdir(parents=True, exist_ok=True)
    environment = cache / f"metrics-py{sys.version_info.major}.{sys.version_info.minor}-{identity}"
    python = environment / "bin/python"
    with (cache / f"{environment.name}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not python.exists():
            if run([sys.executable, "-m", "venv", str(environment)], root, log):
                raise RuntimeError(f"Cannot create metrics environment; see {log}")
        marker = environment / "requirements.sha256"
        if not marker.exists() or marker.read_text() != identity:
            if run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                    "--requirement", str(requirements)], root, log):
                raise RuntimeError(f"Cannot install pinned metrics tools; see {log}")
            marker.write_text(identity)
    return python


def native_gradle(root, log):
    env = dict(os.environ)
    if not env.get("JAVA_HOME") and sys.platform == "darwin":
        java = subprocess.run(["/usr/libexec/java_home", "-v", "25"], text=True, capture_output=True)
        if java.returncode == 0:
            env["JAVA_HOME"] = java.stdout.strip()
    return run([str(root / "gradlew"), "qualityKotlinCheck", "--continue", "--console=plain",
                "--no-daemon", "--build-cache"], root, log, env)


def docker_gradle(root, log):
    run_id = os.environ.get("LAB02_RUN_ID", f"local-{time.time_ns()}")
    if any(character not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for character in run_id):
        raise ValueError("Invalid LAB02_RUN_ID")
    image = os.environ.get("TEST_IMAGE", f"modweave-tests:{run_id}")
    code = run(["docker", "build", "--file", "docker/test/Dockerfile", "--tag", image, "."], root, log)
    if code:
        return code
    cache = Path(os.environ.get("GRADLE_CACHE_DIR", str(root / ".gradle/docker"))).resolve()
    dependencies = Path(os.environ.get("GRADLE_DEPENDENCY_CACHE_DIR", str(Path.home() / ".gradle/caches"))).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    dependencies.mkdir(parents=True, exist_ok=True)
    wrapper = Path.home() / ".gradle/wrapper"
    if not (cache / "wrapper").exists() and wrapper.exists():
        shutil.copytree(wrapper, cache / "wrapper")
    return run([
        "docker", "run", "--rm", "--init", "--name", f"modweave-{run_id}-quality-checks",
        "--label", f"modweave.test-run={run_id}-quality",
        "--volume", f"{root}:/workspace", "--volume", f"{cache}:/root/.gradle",
        "--volume", f"{dependencies}:/dependency-cache:ro", "--env", "GRADLE_RO_DEP_CACHE=/dependency-cache",
        "--workdir", "/workspace", image, "qualityKotlinCheck", "--continue", "--console=plain",
        "--no-daemon", "--build-cache",
    ], root, log)


def write_junit(output, results, duration):
    suite = ET.Element("testsuite", name="lab07.quality", tests=str(len(results)),
                       failures=str(sum(code != 0 for _, code in results)), errors="0", skipped="0",
                       time=f"{duration:.3f}")
    for name, code in results:
        case = ET.SubElement(suite, "testcase", classname="lab07.quality", name=name)
        if code:
            ET.SubElement(case, "failure", message=f"Exit code {code}. See the job log for details.").text = (
                plain_log(output / "stage.log")[-12000:])
    ET.ElementTree(suite).write(output / "quality.xml", encoding="utf-8", xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Report directory (default: build/reports/quality)")
    parser.add_argument("--docker", action="store_true", help="Use the CI JDK 25 image for Gradle")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = (args.output or root / "build/reports/quality").resolve()
    output.mkdir(parents=True, exist_ok=True)
    for name in ("metrics.json", "metrics.csv", "metrics.md", "metrics.xml", "quality.xml", "quality-status.json", "stage.log"):
        (output / name).unlink(missing_ok=True)
    detekt = root / "build/reports/quality/detekt"
    if detekt.exists():
        shutil.rmtree(detekt)
    if output / "detekt" != detekt and (output / "detekt").exists():
        shutil.rmtree(output / "detekt")
    log = output / "stage.log"
    started = time.monotonic()
    results = []
    try:
        python = tools_python(root, log)
        metrics_code = run([str(python), str(root / "scripts/kotlin-metrics.py"),
                            "--root", str(root), "--output", str(output)], root, log)
        if metrics_code and not (output / "metrics.xml").exists():
            results.append(("Cyclomatic and Halstead analysis completed", metrics_code))
        kotlin_code = docker_gradle(root, log) if args.docker else native_gradle(root, log)
        results.append(("Kotlin AST complexity <= 10, ktfmt and type checking (including tests and BDD)", kotlin_code))
        code = int(bool(metrics_code or kotlin_code))
    except Exception as error:
        message = f"Quality setup or execution failed: {error}"
        with log.open("a", encoding="utf-8") as stream:
            stream.write(message + "\n")
        print(message, file=sys.stderr)
        results.append(("Quality setup and execution", 1))
        code = 1
    if detekt.exists() and output / "detekt" != detekt:
        shutil.copytree(detekt, output / "detekt")
    elapsed = time.monotonic() - started
    write_junit(output, results, elapsed)
    metrics = json.loads((output / "metrics.json").read_text(encoding="utf-8")) if (output / "metrics.json").exists() else {}
    status = {"status": "failed" if code else "passed", "duration": round(elapsed, 3),
              "source_sha256": metrics.get("source_sha256"), "runtime": "docker" if args.docker else "native",
              "metrics": metrics.get("summary"), "kotlin_checks": [dict(name=name, exit_code=value) for name, value in results]}
    (output / "quality-status.json").write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    print(f'Lab07 quality: {status["status"]}; reports: {output}')
    if code:
        print(f'Details: {log}', file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
