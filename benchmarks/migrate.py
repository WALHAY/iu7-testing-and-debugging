#!/usr/bin/env python3
"""One-time conversion of legacy plain trial folders to compact JSON files; no ZIP required."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

from results import atomic_json, pack_trial, read_results, save_trial


def migrate(root):
    root = Path(root)
    existing = read_results(root)[0] if (root / "experiment.json").exists() else None
    if existing and not (root / "manifest.json").exists():
        return existing
    old = json.loads((root / "manifest.json").read_text())
    if old.get("schema_version") != 2 or old.get("experiment") != "modweave-jpa-sql":
        raise ValueError("Only the old JPA/SQL experiment can be converted")
    for name, digest in old["source_sha256"].items():
        if hashlib.sha256((root / "sources" / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Source snapshot hash mismatch: {name}")
    trial_data = []
    for record in old["trials"]:
        folder = root / record["folder"]
        for name, digest in record["sha256"].items():
            if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
                raise ValueError(f"Result hash mismatch: {folder / name}")
        evidence = json.loads((folder / "container.json").read_text())
        if evidence["containers"] != record["containers"]:
            raise ValueError("Container evidence differs from manifest")
        trial_data.append(pack_trial(record, json.loads((folder / "jmh.json").read_text()),
                                     (folder / "phases.csv").read_text(), (folder / "jmh.log").read_text()))
    manifest = {**old, "schema_version": 3, "trials": []}
    for data in trial_data:
        path = root / f"measurements/run-{data['trial']:04d}.json"
        # An interrupted conversion may have published this exact file already.
        if path.exists():
            if json.loads(path.read_text()) != data:
                raise ValueError(f"Conflicting measurements: {path}")
            entry = dict(trial=data["trial"], file=path.relative_to(root).as_posix(),
                         sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                         started_utc=data["started_utc"], finished_utc=data["finished_utc"],
                         elapsed_seconds=data["elapsed_seconds"])
        else:
            entry = save_trial(root, manifest, data)
        manifest["trials"].append(entry)
    if existing:
        if any(entry not in existing["trials"] for entry in manifest["trials"]):
            raise ValueError("Legacy measurements conflict with the converted experiment")
        manifest = existing
    else:
        atomic_json(root / "experiment.json", manifest)
        try:
            read_results(root)  # Verify before removing redundant legacy artifacts.
        except Exception:
            (root / "experiment.json").unlink()
            raise
    for record in old["trials"]:
        shutil.rmtree(root / record["folder"])
    shutil.rmtree(root / "sources")
    for name in ("manifest.json", "raw.zip", "build.log"):
        (root / name).unlink(missing_ok=True)
    return manifest


def main():
    import fcntl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    with (args.directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        manifest = migrate(args.directory)
    print(f"Сохранено прогонов: {len(manifest['trials'])}. Данные: {args.directory / 'measurements'}")


if __name__ == "__main__":
    main()
