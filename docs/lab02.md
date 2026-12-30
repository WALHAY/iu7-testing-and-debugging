# Laboratory work 2

The GitLab pipeline runs `unit → integration → e2e`. A final `report` job runs even after a failure: subsequent test stages stay skipped, while the report includes their skipped status. All three test stages use `docker/test/Dockerfile`; the shell Runner needs Docker access, Bash and Python 3. The image supplies JDK 25, Gradle Wrapper, curl, Python and tcpdump.

Run the complete pipeline locally from the lab directory:

```sh
./scripts/ci-test.sh all
```

Run a single stage, or pass additional Gradle test options:

```sh
./scripts/ci-test.sh unit
./scripts/ci-test.sh integration
./scripts/ci-test.sh e2e
./scripts/ci-test.sh integration --tests '*StorageTransactionsTest'
```

Gradle tests use `--rerun-tasks` so repeated runs execute the tests again. Each working copy has its own writable cache in `.gradle/docker`; downloaded dependencies in `~/.gradle/caches` are shared read-only via `GRADLE_RO_DEP_CACHE`. The wrapper distribution is copied from the existing local cache when available. Two developers can run the commands concurrently from separate working copies on the same Docker host.

Each invocation gets a unique `LAB02_RUN_ID` (the pipeline ID in CI). E2E uses a separate Compose project, private named volumes and dynamically allocated host ports. Its test client connects to `http://app:8080/api/v1` inside that project's network. The normal development Compose defaults are unchanged.

Integration tests create isolated PostgreSQL and SeaweedFS containers and apply `sql/init.sql` followed by `sql/storage-cleanup.sql`. The test JVM writes its Testcontainers session ID to the stage artifacts. On success, failure or SIGINT/SIGTERM, the runner removes only that run's resources and verifies that no matching containers, volumes or networks remain. GitLab `after_script` repeats cleanup if the process was interrupted. A cleanup error fails the normal stage; it is not silently discarded.

The E2E scenario registers a unique user, logs in, lists games, checks that an anonymous profile update returns 401, updates the profile with the access token, and verifies the persisted name and username. tcpdump captures this traffic independently of curl. Stage artifacts include:

- `e2e.xml`: JUnit result, including a failure before the scenario completes;
- `e2e.pcap`: capture to open in Wireshark;
- `e2e-traffic.txt`: decoded HTTP traffic from the capture;
- `e2e-http.log` and `e2e-*.json`: curl diagnostics and response bodies;
- `status.json`, `stage.log`, `cleanup.log` and `app.log`: stage status and diagnostics.

Results live under `artifacts/<run-id>/<stage>/`. The final `artifacts/<run-id>/report/index.html` contains a chart and a table of the last 30 runs, including test counts, stage status and duration. `tests.xml` consolidates test results; `stages.xml` explicitly marks stages that did not run as skipped. A skipped stage is represented by one record, not an invented list of tests that were never discovered.

`scripts/test-report.py` uses only Python's standard library. History is stored in `build/test-history/history.json`; GitLab restores it with a branch-specific cache and serializes report jobs with `resource_group`. Local concurrent report writers use a file lock. The HTML and a copy of the history are uploaded as artifacts.

Useful overrides:

| Variable | Purpose |
| --- | --- |
| `LAB02_RUN_ID` | Explicit unique lowercase run ID, shared by separate stages of one run. |
| `LAB02_ARTIFACTS_DIR` | Artifact root instead of `artifacts/`. |
| `LAB02_HISTORY_DIR` | Persistent history directory instead of `build/test-history/`. |
| `GRADLE_CACHE_DIR` | Writable cache instead of `.gradle/docker`; use a separate directory for each working copy. |
| `GRADLE_DEPENDENCY_CACHE_DIR` | Shared read-only dependency cache instead of `~/.gradle/caches`. |

To demonstrate failure handling without changing any tests:

```sh
./scripts/ci-test.sh all --tests 'NoSuchTest'
```

The unit stage fails because no tests match, integration and E2E do not run, and the final report contains their skipped status. To check interruption cleanup, send SIGTERM to an integration/E2E runner while its containers are active, then inspect `cleanup.log` and Docker resources. Cleanup can also be repeated explicitly with the same run ID:

```sh
LAB02_RUN_ID=<run-id> ./scripts/ci-test.sh cleanup integration
LAB02_RUN_ID=<run-id> ./scripts/ci-test.sh cleanup e2e
```

The Russian requirement-by-requirement defense checklist is in [lab02-checklist.md](lab02-checklist.md).
