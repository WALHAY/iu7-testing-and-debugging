"""Plain JSON measurements, integrity checks and weighted latency statistics."""
import csv
import hashlib
import io
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

SCENARIOS = {"detail": "Карточка мода", "search": "Поиск каталога",
             "download": "Счётчик скачиваний", "mixed": "Обновление и чтение файла"}
BACKENDS = {"jpa": "JPA / Hibernate", "sql": "JDBC / SQL"}
PERCENTILES = (50, 75, 90, 95, 99)
JVM_ARGS = ["-Xms256m", "-Xmx256m", "-XX:+UseSerialGC", "-XX:ActiveProcessorCount=1"]
# Collector/report implementation is separate from the measured JVM code.
COLLECTOR_FILES = {"benchmarks/run.py", "benchmarks/results.py"}


def measurement_sources(hashes):
    return {name: digest for name, digest in hashes.items() if name not in COLLECTOR_FILES}


def atomic_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def key(name, mode, size):
    return f"{name.rsplit('.', 1)[-1]}:{mode}:{size}"


def expected_keys(settings):
    return {f"{scenario}_{backend}:sample:{size}" for scenario in SCENARIOS
            for backend in BACKENDS for size in settings["sizes"]} | {"empty:avgt:", "empty:sample:"}


def pack_trial(record, records, phase_csv, log):
    """Keep the original JMH data, phase counters and diagnostics in one plain file."""
    phases = list(csv.DictReader(io.StringIO(phase_csv)))
    checks = []
    for match in re.finditer(r"VERIFIED ([^\r\n]+)", log):
        checks.append({name: int(value) for name, value in re.findall(r"([\w.]+)=(\d+)", match[1])})
    return {**{k: v for k, v in record.items() if k not in ("folder", "sha256")},
            "schema_version": 1, "benchmarks": records, "phases": phases, "checks": checks}


def validate_trial(trial, settings):
    if trial.get("schema_version") != 1 or trial["exit_code"] != 0:
        raise ValueError("Invalid or failed trial")
    if set(trial["containers"]) != {"app", "db"}:
        raise ValueError("Missing container evidence")
    if datetime.fromisoformat(trial["finished_utc"]) <= datetime.fromisoformat(trial["started_utc"]):
        raise ValueError("Invalid trial timestamps")
    for kind, container in trial["containers"].items():
        memory = (1024 if kind == "app" else 512) * 1024 * 1024
        if container["limits"] != dict(CpusetCpus="0", NanoCpus=1_000_000_000, Memory=memory,
                                       MemorySwap=memory, PidsLimit=256):
            raise ValueError("Unexpected Docker resource limits")
    records = trial["benchmarks"]
    phase_rows = trial["phases"]
    phases = {key(p["benchmark"], p["mode"], p["size"]): p for p in phase_rows}
    keys = [key(r["benchmark"], r["mode"], r.get("params", {}).get("size", "")) for r in records]
    expected = expected_keys(settings)
    if set(keys) != expected or len(keys) != len(expected) or set(phases) != expected or len(phase_rows) != len(expected):
        raise ValueError("Missing or duplicate measurements")
    if Counter(c["size"] for c in trial["checks"]) != Counter({size: 8 for size in settings["sizes"]}):
        raise ValueError("Missing workload equivalence checks")
    rows = {}
    for identity, record in zip(keys, records):
        metric = record["primaryMetric"]
        if (record["threads"] != 1 or record["forks"] != 1 or record["jvmArgs"] != JVM_ARGS
                or record["warmupIterations"] != settings["warmup_iterations"]
                or record["measurementIterations"] != settings["measurement_iterations"]
                or record["warmupTime"] != f"{settings['time_ms']} ms"
                or record["measurementTime"] != f"{settings['time_ms']} ms"
                or record["jmhVersion"] != "1.37" or metric["scoreUnit"] != "ns/op"
                or record["warmupBatchSize"] != 1 or record["measurementBatchSize"] != 1):
            raise ValueError(f"Unexpected JMH settings: {identity}")
        if not identity.startswith("empty:") and record["params"] != dict(
                size=identity.rsplit(":", 1)[-1], pageSize=str(settings["page_size"])):
            raise ValueError("Unexpected workload parameters")
        phase = {k: int(v) for k, v in phases[identity].items()
                 if k not in ("benchmark", "mode", "size", "page_size")}
        if not phase["started_ms"] <= phase["measurement_started_ms"] <= phase["finished_ms"]:
            raise ValueError("Invalid phase timestamps")
        if (phase["warmup_operations"] <= 0 or phase["measurement_operations"] <= 0
                or phase["teardown_operations"] != 0 or phase["total_operations"] !=
                phase["warmup_operations"] + phase["measurement_operations"]):
            raise ValueError("Invalid phase operation counts")
        if not math.isfinite(metric["score"]) or metric["score"] < 0:
            raise ValueError("Invalid measurement")
        histogram = Counter()
        for fork in metric.get("rawDataHistogram", []):
            for iteration in fork:
                for value, count in iteration:
                    if not math.isfinite(value) or value < 0 or not isinstance(count, int) or count < 1:
                        raise ValueError("Invalid sample")
                    histogram[value] += count
        if record["mode"] == "sample" and not 0 < sum(histogram.values()) <= phase["measurement_operations"]:
            raise ValueError("Invalid number of samples")
        rows[identity] = dict(trial=trial["trial"], score=metric["score"], histogram=histogram,
                              jvm=[record[k] for k in ("jdkVersion", "vmName", "vmVersion")], **phase)
    return rows


def save_trial(root, manifest, trial):
    """Publish a complete immutable trial; the manifest is committed by the caller."""
    validate_trial(trial, manifest["settings"])
    name = f"measurements/run-{trial['trial']:04d}.json"
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise ValueError(f"Refusing to overwrite existing measurements: {path}")
    atomic_json(path, trial)
    return dict(trial=trial["trial"], file=name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                started_utc=trial["started_utc"], finished_utc=trial["finished_utc"],
                elapsed_seconds=trial["elapsed_seconds"])


def read_results(path):
    root = Path(path)
    if root.is_file():
        if root.name != "experiment.json":
            raise ValueError("Укажите папку с experiment.json и measurements, а не архив")
        root = root.parent
    manifest = json.loads((root / "experiment.json").read_text())
    if manifest.get("schema_version") != 3 or manifest.get("experiment") != "modweave-jpa-sql":
        raise ValueError("Not a JPA/SQL experiment; old loop/Sequence data cannot be merged")
    rows = defaultdict(list)
    seen = set()
    seen_images = set()
    previous_finish = None
    runtime = None
    for entry in manifest["trials"]:
        if entry["trial"] in seen:
            raise ValueError("Duplicate trial")
        seen.add(entry["trial"])
        expected_file = f"measurements/run-{entry['trial']:04d}.json"
        if entry["file"] != expected_file:
            raise ValueError("Unexpected measurement filename")
        data = (root / expected_file).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"Measurement hash mismatch: {expected_file}")
        trial = json.loads(data)
        for field in ("trial", "started_utc", "finished_utc", "elapsed_seconds"):
            if trial[field] != entry[field]:
                raise ValueError("Measurement metadata differs from experiment")
        start = datetime.fromisoformat(trial["started_utc"])
        if previous_finish and start < previous_finish:
            raise ValueError("Trials overlap or are out of order")
        previous_finish = datetime.fromisoformat(trial["finished_utc"])
        for kind, container in trial["containers"].items():
            if container["image_id"] in seen_images:
                raise ValueError("Trials must have separate images")
            seen_images.add(container["image_id"])
            if container["layers"] != manifest["base_layers" if kind == "app" else "postgres_layers"]:
                raise ValueError("Trial filesystem differs from base")
        for identity, row in validate_trial(trial, manifest["settings"]).items():
            if runtime and runtime != row["jvm"]:
                raise ValueError("JVM changed between trials")
            runtime = row["jvm"]
            rows[identity].append(row)
    return manifest, rows


def percentile(histogram, percent):
    rank = max(1, math.ceil(sum(histogram.values()) * percent / 100))
    count = 0
    for value, frequency in sorted(histogram.items()):
        count += frequency
        if count >= rank:
            return value
    raise ValueError("Empty histogram")


def summarize(rows):
    summary = {}
    for identity, trials in rows.items():
        hist = Counter()
        for trial in trials:
            hist.update(trial["histogram"])
        result = dict(trials=len(trials), samples=sum(hist.values()),
                      operations={phase: sum(t[f"{phase}_operations"] for t in trials)
                                  for phase in ("warmup", "measurement", "teardown", "total")},
                      fork_seconds=sum(t["finished_ms"] - t["started_ms"] for t in trials) / 1000,
                      mean_ns=statistics.mean(t["score"] for t in trials))
        if hist:
            result.update(mean_ns=sum(v * n for v, n in hist.items()) / sum(hist.values()),
                          percentiles_ns={f"p{p}": percentile(hist, p) for p in PERCENTILES},
                          min_ns=min(hist), max_ns=max(hist),
                          outside_recommended_range=sum(n for v, n in hist.items() if not 100 <= v <= 50_000_000))
        summary[identity] = result
    return summary
