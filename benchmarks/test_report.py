"""Statistics, immutable plain measurements, migration and accumulation without Docker."""
import copy
import csv
import hashlib
import io
import json
import re
import tempfile
import unittest
from argparse import Namespace
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from migrate import migrate
from report import build_report, script_json
from results import (JVM_ARGS, atomic_json, expected_keys, measurement_sources,
                     percentile, read_results, save_trial, summarize, validate_trial)
from run import DEFAULTS, settings_for

SETTINGS = dict(sizes=[100], page_size=10, warmup_iterations=1, measurement_iterations=1, time_ms=100)


def experiment():
    return dict(schema_version=3, experiment="modweave-jpa-sql", settings=SETTINGS,
                source_sha256={}, base_layers=["app-layer"], postgres_layers=["db-layer"],
                trials=[], attempts=[])


def trial(number=1):
    started = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=number * 10)
    records, phases = [], []
    for identity in sorted(expected_keys(SETTINGS)):
        name, mode, size = identity.split(":")
        benchmark = "lab03." + ("OverheadBenchmark." if name == "empty" else "RepositoryBenchmark.") + name
        metric = dict(score=1000, scoreUnit="ns/op")
        if mode == "sample":
            metric["rawDataHistogram"] = [[[[100, 1], [1000, 2]]]]
        records.append(dict(benchmark=benchmark, mode=mode, primaryMetric=metric, threads=1,
                            forks=1, jvmArgs=JVM_ARGS, warmupIterations=1, measurementIterations=1,
                            warmupTime="100 ms", measurementTime="100 ms", jmhVersion="1.37",
                            warmupBatchSize=1, measurementBatchSize=1, jdkVersion="25", vmName="test",
                            vmVersion="25", **({"params": {"size": size, "pageSize": "10"}} if size else {})))
        phases.append(dict(benchmark=benchmark, mode=mode, size=size, page_size="10" if size else "",
                           started_ms=100, measurement_started_ms=200, finished_ms=300,
                           warmup_operations=10, measurement_operations=3, teardown_operations=0,
                           total_operations=13))
    containers = {}
    for kind, memory in (("app", 1024), ("db", 512)):
        containers[kind] = dict(image_id=f"{kind}-{number}", layers=[f"{kind}-layer"],
            limits=dict(CpusetCpus="0", NanoCpus=1_000_000_000, Memory=memory * 1024 ** 2,
                        MemorySwap=memory * 1024 ** 2, PidsLimit=256))
    check = {"size": 100, "detail.jpa.sql": 6, "detail.sql.sql": 4,
             "search.jpa.sql": 52, "search.sql.sql": 5, "download.sql": 1, "mixed.sql": 2}
    return dict(schema_version=1, trial=number, seed=number, started_utc=started.isoformat(),
                finished_utc=(started + timedelta(seconds=1)).isoformat(), elapsed_seconds=1,
                exit_code=0, containers=containers, benchmarks=records, phases=phases, checks=[check] * 8)


class StatisticsTest(unittest.TestCase):
    def test_all_five_percentiles_weight_repeated_measurements(self):
        histogram = Counter({100: 94, 1000: 5, 10000: 1})
        self.assertEqual([100, 100, 100, 1000, 1000],
                         [percentile(histogram, p) for p in (50, 75, 90, 95, 99)])
        self.assertEqual(10000, percentile(histogram, 100))

    def test_nearest_rank_uses_ceiling(self):
        self.assertEqual(30, percentile(Counter({30: 1, 10: 1, 20: 1}), 75))

    def test_empty_histogram_is_not_zero_latency(self):
        with self.assertRaises(ValueError):
            percentile(Counter(), 50)

    def test_merge_weights_samples_and_keeps_outliers(self):
        rows = validate_trial(trial(), SETTINGS)
        a = rows["detail_jpa:sample:100"]
        a.update(histogram=Counter({100: 1}), score=100)
        b = dict(a, histogram=Counter({1000: 99}), score=1000)
        stats = summarize({"detail_jpa:sample:100": [a, b]})["detail_jpa:sample:100"]
        self.assertEqual(991, stats["mean_ns"])
        self.assertEqual(1000, stats["percentiles_ns"]["p50"])
        a["histogram"] = Counter({50_000_001: 1, 100: 1})
        stats = summarize({"a": [a]})["a"]
        self.assertEqual(1, stats["outside_recommended_range"])
        self.assertEqual(50_000_001, stats["percentiles_ns"]["p99"])


class HtmlReportTest(unittest.TestCase):
    def test_report_embeds_samples_and_keeps_all_percentiles_with_one_or_five_trials(self):
        for count in (1, 5):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root, manifest = Path(directory), experiment()
                manifest["environment"] = {"test": True}
                for n in range(1, count + 1):
                    manifest["trials"].append(save_trial(root, manifest, trial(n)))
                atomic_json(root / "experiment.json", manifest)
                before = {p: p.read_bytes() for p in root.rglob('*.json')}
                output = root / "report.html"
                _, summary = build_report(root, output)
                document = output.read_text()
                payload = json.loads(re.search(r'<script type="application/json" id="chart-data">(.*?)</script>',
                                               document, re.S)[1])
                self.assertEqual([50, 75, 90, 95, 99], payload["percentiles"])
                self.assertEqual({f"{s}-100" for s in ("detail", "search", "download", "mixed")}, set(payload["panels"]))
                for identity, groups in payload["panels"].items():
                    scenario, size = identity.split('-')
                    for backend, trials in groups.items():
                        histogram = Counter()
                        for t in trials:
                            histogram.update(dict(t["histogram"]))
                        self.assertEqual(count, len(trials))
                        self.assertEqual(list(range(1, count + 1)), [t["trial"] for t in trials])
                        self.assertTrue(all(t["minutes"] == 0 for t in trials))
                        self.assertEqual(summary[f"{scenario}_{backend}:sample:{size}"]["percentiles_ns"],
                                         {f"p{p}": percentile(histogram, p) for p in payload["percentiles"]})
                for p in payload["percentiles"]:
                    # Four scenario tables plus overhead, even without JavaScript.
                    self.assertEqual(5, document.count(f'<th scope="col" data-percentile="{p}">'))
                    self.assertRegex(document, f'<option value="{p}"[^>]*>p{p} · {p}%</option>')
                self.assertIn('<option value="95" selected>', document)
                self.assertIn('createElementNS', document)
                self.assertNotIn('<svg', document)  # Charts are drawn on opening, not pre-rendered.
                self.assertNotRegex(document, r'<script[^>]+src=|<link[^>]+href=|<img[^>]+src=')
                self.assertEqual(before, {p: p.read_bytes() for p in root.rglob('*.json') if p.name != 'report.json'})
                self.assertEqual({'experiment.json', 'measurements', 'report.html', 'report.json'},
                                 {p.name for p in root.iterdir()})
                exported = json.loads((root / 'report.json').read_text())
                self.assertEqual(manifest, exported['experiment'])
                self.assertEqual(summary, exported['summary'])
                self.assertEqual([trial(n) for n in range(1, count + 1)], exported['measurements'])
                footer = re.search(r'<footer>(.*?)</footer>', document, re.S)[1]
                self.assertEqual(['report.json'], re.findall(r'<a href="([^"]+)"', footer))
                self.assertIn('download', footer)

    def test_embedded_json_cannot_close_script_element(self):
        original = {"text": '</script><script>alert("unexpected")</script>\u2028'}
        encoded = script_json(original)
        self.assertNotIn('<', encoded)
        self.assertEqual(original, json.loads(encoded))


class AccumulationTest(unittest.TestCase):
    def args(self, **kwargs):
        return Namespace(**{**dict.fromkeys(DEFAULTS), **kwargs})

    def test_resume_inherits_settings(self):
        self.assertEqual(SETTINGS, settings_for(self.args(), SETTINGS))

    def test_changed_settings_require_new_experiment(self):
        with self.assertRaisesRegex(ValueError, "settings differ"):
            settings_for(self.args(time_ms=10), DEFAULTS)

    def test_page_must_be_smaller_than_visible_dataset(self):
        with self.assertRaisesRegex(ValueError, "visible mods"):
            settings_for(self.args(sizes=[20], page_size=20))

    def test_old_loop_benchmark_cannot_be_merged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            atomic_json(root / "experiment.json", {"schema_version": 1})
            with self.assertRaisesRegex(ValueError, "old loop/Sequence"):
                read_results(root)

    def test_append_preserves_previous_file_and_ignores_failed_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            root, manifest = Path(directory), experiment()
            manifest["trials"].append(save_trial(root, manifest, trial()))
            first = (root / manifest["trials"][0]["file"]).read_bytes()
            manifest["trials"].append(save_trial(root, manifest, trial(2)))
            manifest["attempts"].append(dict(trial=3, status="failed"))
            (root / "measurements/run-0003.json").write_text("incomplete")
            atomic_json(root / "experiment.json", manifest)
            _, rows = read_results(root)
            self.assertEqual(first, (root / manifest["trials"][0]["file"]).read_bytes())
            self.assertTrue(all(s["trials"] == 2 for s in summarize(rows).values()))

    def test_existing_measurement_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root, manifest = Path(directory), experiment()
            save_trial(root, manifest, trial())
            with self.assertRaisesRegex(ValueError, "overwrite"):
                save_trial(root, manifest, trial())

    def test_measurement_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root, manifest = Path(directory), experiment()
            manifest["trials"].append(save_trial(root, manifest, trial()))
            atomic_json(root / "experiment.json", manifest)
            (root / manifest["trials"][0]["file"]).write_text("changed")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                read_results(root)

    def test_incomplete_scenario_or_bad_counts_cannot_be_published(self):
        for mutation in (lambda t: t["benchmarks"].pop(),
                         lambda t: t["phases"][0].update(total_operations=999)):
            with tempfile.TemporaryDirectory() as directory:
                data = trial()
                mutation(data)
                with self.assertRaises(ValueError):
                    save_trial(Path(directory), experiment(), data)
                self.assertFalse((Path(directory) / "measurements").exists())

    def test_accumulation_continues_above_100_with_synthetic_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root, manifest = Path(directory), experiment()
            for number in range(1, 102):
                manifest["trials"].append(save_trial(root, manifest, trial(number)))
            atomic_json(root / "experiment.json", manifest)
            _, rows = read_results(root)
            self.assertTrue(all(s["trials"] == 101 for s in summarize(rows).values()))

    def test_measured_code_is_separate_from_collector_presentation(self):
        original = {"benchmarks/run.py": "old", "benchmarks/src/main/java/Test.java": "same"}
        self.assertEqual(measurement_sources(original), measurement_sources(dict(original, **{"benchmarks/run.py": "new"})))
        self.assertNotEqual(measurement_sources(original), {"benchmarks/src/main/java/Test.java": "changed"})

    def test_atomic_json_replaces_previous_document(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiment.json"
            atomic_json(path, {"trials": [1]})
            atomic_json(path, {"trials": [1, 2]})
            self.assertEqual([1, 2], json.loads(path.read_text())["trials"])
            self.assertFalse(path.with_suffix(".json.tmp").exists())


class MigrationTest(unittest.TestCase):
    def test_conversion_preserves_measurements_and_removes_redundant_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root, data = Path(directory), trial()
            old = dict(experiment(), schema_version=2)
            old["source_sha256"] = {"source.kt": hashlib.sha256(b"original").hexdigest()}
            (root / "sources").mkdir()
            (root / "sources/source.kt").write_bytes(b"original")
            folder = root / "trial-0001"
            folder.mkdir()
            record = {k: v for k, v in data.items() if k not in ("benchmarks", "phases", "checks", "schema_version")}
            record["folder"] = folder.name
            atomic_json(folder / "container.json", record)
            atomic_json(folder / "jmh.json", data["benchmarks"])
            stream = io.StringIO()
            writer = csv.DictWriter(stream, fieldnames=data["phases"][0])
            writer.writeheader(); writer.writerows(data["phases"])
            (folder / "phases.csv").write_text(stream.getvalue())
            (folder / "jmh.log").write_text(''.join("VERIFIED " + ' '.join(f"{k}={v}" for k,v in c.items()) + '\n' for c in data["checks"]))
            record["sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
            old["trials"] = [record]
            atomic_json(root / "manifest.json", old)
            (root / "raw.zip").write_bytes(b"redundant old archive")
            migrate(root)
            _, rows = read_results(root)
            expected = {k: [row] for k,row in validate_trial(data, SETTINGS).items()}
            self.assertEqual(summarize(expected), summarize(rows))
            self.assertEqual(json.loads((root / "measurements/run-0001.json").read_text())["benchmarks"], data["benchmarks"])
            self.assertEqual({"experiment.json", "measurements"}, {p.name for p in root.iterdir()})
            self.assertEqual(1, len(migrate(root)["trials"]))


if __name__ == "__main__":
    unittest.main()
