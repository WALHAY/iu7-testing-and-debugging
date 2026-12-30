#!/usr/bin/env python3
"""Accumulate independent JPA/SQL trials in disposable, single-core Docker environments."""

import argparse
import fcntl
import hashlib
import json
import platform
import subprocess
import time
import uuid
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from results import (atomic_json, measurement_sources, pack_trial, read_results,
                     save_trial, validate_trial)

ROOT = Path(__file__).resolve().parent.parent
POSTGRES = "postgres:16-alpine@sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea"
DEFAULTS = dict(sizes=[1000, 10000], page_size=20, warmup_iterations=3,
                measurement_iterations=3, time_ms=200)


def docker(*args, **kwargs):
    return subprocess.run(["docker", *map(str, args)], check=True, text=True, **kwargs)


def inspect(kind, name):
    return json.loads(docker(kind, "inspect", name, capture_output=True).stdout)[0]


def source_hashes():
    paths = [ROOT / p for p in ("gradlew", "build.gradle", "settings.gradle", "sql/init.sql",
             "benchmarks/build.gradle", "benchmarks/Dockerfile", "benchmarks/Dockerfile.trial",
             "benchmarks/run.py", "benchmarks/results.py")]
    for folder in ("gradle", "benchmarks/src/main", "layers/business-logic/src/main",
                   "layers/data-access/src/main"):
        paths.extend(sorted((ROOT / folder).rglob("*")))
    paths.extend(ROOT / f"layers/{layer}/build.gradle" for layer in ("business-logic", "data-access", "ui"))
    return measurement_sources({str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in paths if p.is_file()})


def limits(memory, network):
    return ["--cpuset-cpus=0", "--cpus=1", f"--memory={memory}", f"--memory-swap={memory}",
            "--pids-limit=256", f"--network={network}"]


def run_trial(output, manifest, number):
    with tempfile.TemporaryDirectory(prefix=f".run-{number:04d}-", dir=output) as directory:
        folder = Path(directory)
        try:
            return collect_trial(output, manifest, number, folder)
        except BaseException:
            with (output / ".last-error.log").open("w") as error:
                for name in ("build.log", "jmh.log", "postgres.log"):
                    if (folder / name).exists():
                        error.write(f"\n{name}\n" + (folder / name).read_text(errors="replace"))
            raise


def collect_trial(output, manifest, number, folder):
    token = f"lab03-{uuid.uuid4().hex[:12]}"
    network, db, app = token, token + "-db", token + "-app"
    images = {"app": token + ":app", "db": token + ":db"}
    base_tags = {kind: token + ":base-" + kind for kind in images}
    record = dict(trial=number, seed=number, started_utc=utc())
    started = time.monotonic()
    try:
        with (folder / "build.log").open("w") as log:
            for kind, base in (("app", manifest["base_image_id"]), ("db", manifest["postgres_image_id"])):
                # Dockerfile FROM resolves names, not local sha256 image IDs.
                if kind == "app":
                    docker("tag", base, base_tags[kind])
                reference = base_tags[kind] if kind == "app" else POSTGRES
                docker("build", "-f", ROOT / "benchmarks/Dockerfile.trial",
                       "--build-arg", f"BASE_IMAGE={reference}", "--build-arg", f"TRIAL_ID={token}-{kind}",
                       "-t", images[kind], ROOT / "benchmarks", stdout=log, stderr=subprocess.STDOUT)
        docker("network", "create", "--internal", network, capture_output=True)
        docker("run", "-d", "--name", db, *limits("512m", network), "--network-alias=db",
               "--tmpfs", "/var/lib/postgresql/data:rw,size=384m",
               "-e", "POSTGRES_USER=benchmark", "-e", "POSTGRES_PASSWORD=benchmark",
               "-e", "POSTGRES_DB=lab03", images["db"],
               "-c", "shared_buffers=64MB", "-c", "max_connections=10",
               "-c", "min_wal_size=32MB", "-c", "max_wal_size=64MB",
               "-c", "max_parallel_workers_per_gather=0", capture_output=True)
        # Wait for initialization to finish, including the temporary init server shutdown.
        for _ in range(90):
            ready = subprocess.run(["docker", "exec", db, "pg_isready", "-h", "127.0.0.1",
                                    "-U", "benchmark", "-d", "lab03"], capture_output=True)
            if ready.returncode == 0:
                break
            if not inspect("container", db)["State"]["Running"]:
                raise RuntimeError("PostgreSQL exited; see postgres.log")
            time.sleep(1)
        else:
            raise RuntimeError("PostgreSQL startup timed out")
        settings = manifest["settings"]
        docker("create", "--name", app, *limits("1g", network),
               "-e", "BENCH_DB_URL=jdbc:postgresql://db:5432/lab03?currentSchema=modweave",
               "--mount", f"type=bind,src={folder},dst=/results", images["app"],
               "/results", settings["warmup_iterations"], settings["measurement_iterations"],
               settings["time_ms"], ",".join(map(str, settings["sizes"])), settings["page_size"],
               number, capture_output=True)
        record["containers"] = {}
        for kind, name in (("app", app), ("db", db)):
            config = inspect("container", name)
            image = inspect("image", images[kind])
            expected = manifest["base_layers" if kind == "app" else "postgres_layers"]
            if image["RootFS"]["Layers"] != expected:
                raise RuntimeError("Trial filesystem differs from base")
            record["containers"][kind] = dict(image_id=image["Id"], layers=expected,
                limits={k: config["HostConfig"][k] for k in
                        ("CpusetCpus", "NanoCpus", "Memory", "MemorySwap", "PidsLimit")})
        atomic_json(folder / "container.json", record)
        print(f"  Измеряются {8 * len(settings['sizes']) + 2} комбинаций в отдельных JVM…", flush=True)
        with (folder / "jmh.log").open("w") as log:
            docker("start", "--attach", app, stdout=log, stderr=subprocess.STDOUT)
        state = inspect("container", app)["State"]
        if state["ExitCode"] != 0:
            raise RuntimeError(f"JMH failed (exit {state['ExitCode']}); see {output / '.last-error.log'}")
        if source_hashes() != measurement_sources(manifest["source_sha256"]):
            raise RuntimeError("Measured sources changed during the trial; result not accumulated")
        record.update(finished_utc=utc(), elapsed_seconds=time.monotonic() - started, exit_code=0)
        trial = pack_trial(record, json.loads((folder / "jmh.json").read_text()),
                           (folder / "phases.csv").read_text(), (folder / "jmh.log").read_text())
        validate_trial(trial, settings)
        return trial
    finally:
        with (folder / "postgres.log").open("w") as log:
            subprocess.run(["docker", "logs", db], stdout=log, stderr=subprocess.STDOUT)
        for name in (app, db):
            subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)
        subprocess.run(["docker", "network", "rm", network], capture_output=True)
        for image in [*images.values(), *base_tags.values()]:
            subprocess.run(["docker", "image", "rm", image], capture_output=True)


def utc():
    return datetime.now(timezone.utc).isoformat()


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def settings_for(args, existing=None):
    settings = dict(existing or DEFAULTS)
    for key in DEFAULTS:
        value = getattr(args, key)
        if value is not None:
            settings[key] = value
    settings["sizes"] = sorted(set(settings["sizes"]))
    if any(size - size // 4 <= settings["page_size"] for size in settings["sizes"]):
        raise ValueError("Each size must contain more visible mods (75%) than --page-size")
    if existing and settings != existing:
        raise ValueError("Workload settings differ; choose a new --output directory")
    return settings


def main():
    parser = argparse.ArgumentParser(description="Собрать замеры JPA и SQL в обычные JSON-файлы. Создание отчёта запускается отдельно.")
    parser.add_argument("--iterations", "--trials", dest="iterations", type=positive, default=5,
                        help="число новых прогонов для добавления (по умолчанию: 5; верхнего предела нет)")
    parser.add_argument("--output", type=Path, default=ROOT / "build/lab03/results")
    parser.add_argument("--sizes", nargs="+", type=positive, help="число модов в каталоге; можно несколько размеров")
    parser.add_argument("--page-size", type=positive, help="число модов на странице поиска")
    parser.add_argument("--warmup-iterations", type=positive, help="число фаз прогрева JMH")
    parser.add_argument("--measurement-iterations", type=positive, help="число измерительных фаз JMH")
    parser.add_argument("--time-ms", type=positive, help="длительность одной фазы, мс")
    parser.add_argument("--status", action="store_true", help="показать число сохранённых прогонов без запуска замеров")
    args = parser.parse_args()
    output = args.output.resolve()
    if args.status:
        if not (output / "experiment.json").exists():
            print(f"Нет нового эксперимента в {output}. Для старого формата: python3 benchmarks/migrate.py {output}")
            return
        manifest, _ = read_results(output)
        print(f"Завершено прогонов: {len(manifest['trials'])}; попыток: {len(manifest['attempts'])}")
        print(json.dumps(manifest["settings"], indent=2))
        return
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("This experiment already has an active writer")
        try:
            execute(args, output)
        except (ValueError, RuntimeError, subprocess.CalledProcessError) as failure:
            parser.exit(1, f"{failure}\n")
        except KeyboardInterrupt:
            parser.exit(130, "Interrupted; completed trials are saved. Repeat the command to append.\n")


def execute(args, output):
    path = output / "experiment.json"
    if not path.exists() and (output / "manifest.json").exists():
        from migrate import migrate
        migrate(output)
    manifest = read_results(output)[0] if path.exists() else None
    settings = settings_for(args, manifest["settings"] if manifest else None)
    hashes = source_hashes()
    info = json.loads(docker("info", "--format", "{{json .}}", capture_output=True).stdout)
    environment = dict(host=platform.platform(), machine=platform.machine(),
                       docker={k: info[k] for k in ("ServerVersion", "Architecture", "KernelVersion", "NCPU", "MemTotal")})
    if platform.system() == "Darwin":
        environment["cpu"] = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
    else:
        environment["cpu"] = platform.processor()
    if manifest and (hashes != measurement_sources(manifest["source_sha256"]) or environment != manifest["environment"]):
        raise ValueError("Sources or environment differ; choose a new --output directory")
    if not manifest:
        fingerprint = hashlib.sha256(json.dumps([hashes, settings, environment], sort_keys=True).encode()).hexdigest()
        base = "lab03-orm-sql:" + fingerprint[:20]
        print(f"Подготовка образа; журнал: {output / '.build.log'}", flush=True)
        with (output / ".build.log").open("w") as log:
            docker("build", "--progress=plain", "-f", ROOT / "benchmarks/Dockerfile", "-t", base,
                   ROOT, stdout=log, stderr=subprocess.STDOUT)
        if subprocess.run(["docker", "image", "inspect", POSTGRES], capture_output=True).returncode:
            docker("pull", POSTGRES)
        app_image, db_image = inspect("image", base), inspect("image", POSTGRES)
        if source_hashes() != hashes:
            raise RuntimeError("Sources changed during image build; start again with stable sources")
        manifest = dict(schema_version=3, experiment="modweave-jpa-sql", created_utc=utc(),
                        settings=settings, source_sha256=hashes, environment=environment,
                        base_image_id=app_image["Id"], base_image_tag=base,
                        base_layers=app_image["RootFS"]["Layers"], postgres_image_id=db_image["Id"],
                        postgres_layers=db_image["RootFS"]["Layers"], trials=[], attempts=[])
        atomic_json(path, manifest)
        (output / ".build.log").unlink(missing_ok=True)
    # Resume uses the exact original runtime images; no silent rebuild under the same data.
    inspect("image", manifest["base_image_id"])
    inspect("image", manifest["postgres_image_id"])
    for _ in range(args.iterations):
        number = 1 + max((a["trial"] for a in manifest["attempts"]), default=0)
        attempt = dict(trial=number, started_utc=utc(), status="running")
        manifest["attempts"].append(attempt)
        atomic_json(path, manifest)
        print(f"Прогон {number}; накоплено: {len(manifest['trials'])}", flush=True)
        try:
            trial = run_trial(output, manifest, number)
            record = save_trial(output, manifest, trial)
            manifest["trials"].append(record)
            attempt["status"] = "completed"
            print(f"  Сохранено прогонов: {len(manifest['trials'])} ({record['elapsed_seconds']:.1f} с)", flush=True)
        except BaseException as failure:
            attempt.update(status="failed", error=str(failure))
            raise
        finally:
            atomic_json(path, manifest)
    print(f"Замеры: {output / 'measurements'}. Повтор команды добавит новые прогоны.", flush=True)
    print(f"Отчёт создаётся отдельно: python3 benchmarks/report.py {output}", flush=True)


if __name__ == "__main__":
    main()
