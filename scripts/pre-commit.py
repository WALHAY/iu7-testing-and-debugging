#!/usr/bin/env python3
"""Check the index in a temporary directory, without stashing or editing the worktree."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def git(*arguments):
    return subprocess.check_output(["git", *arguments]).decode("utf-8").strip()


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    prefix = git("rev-parse", "--show-prefix")
    index = subprocess.check_output(["git", "ls-files", "--stage", "-z", "--", "."])
    identity = hashlib.sha256(index).hexdigest()
    report_root = Path(git("rev-parse", "--git-path", "lab07/pre-commit")).resolve()
    report = report_root / f"{time.time_ns()}-{identity[:12]}"
    report.mkdir(parents=True)
    (report_root / "last-report").write_text(str(report) + "\n")
    (report / "index.json").write_text(json.dumps({
        "index_sha256": identity, "checked_content": "git index", "repository": str(root),
    }, indent=2) + "\n")
    with tempfile.TemporaryDirectory(prefix="modweave-lab07-index-") as directory:
        snapshot = Path(directory) / prefix
        paths = subprocess.check_output(["git", "ls-files", "--full-name", "-z", "--", "."])
        subprocess.run(["git", "checkout-index", "-z", "--stdin", f"--prefix={directory}{os.sep}"],
                       cwd=git("rev-parse", "--show-toplevel"), input=paths, check=True)
        command = snapshot / "scripts/quality-check.sh"
        if not command.is_file():
            print("Lab07 quality tooling is missing from the index. Stage scripts and config/quality together.", file=sys.stderr)
            return 1
        env = dict(os.environ)
        for name in git("rev-parse", "--local-env-vars").splitlines():
            env.pop(name, None)
        print("Lab07: checking staged Kotlin complexity, Halstead metrics, formatting and types.", flush=True)
        code = subprocess.run([str(command), "--output", str(report)], cwd=snapshot, env=env).returncode
    print(f"Pre-commit reports: {report}")
    if code:
        print("Commit blocked. Fix and stage the code; git commit --no-verify skips this hook.", file=sys.stderr)
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Pre-commit check failed: {error}", file=sys.stderr)
        sys.exit(1)
