import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from replay import validate_sources


class ReplaySourcesTest(unittest.TestCase):
    def fixture(self, root):
        observability = root / 'observability'
        observability.mkdir()
        sources = {'src/main/application.kt': 'original-application'}
        for name in ('run.py', 'monitor.py', 'k6-hold.sh', 'collector.yaml', 'tracing.py', 'Dockerfile'):
            (observability / name).write_text('measured workload source')
            sources['observability/' + name] = hashlib.sha256((observability / name).read_bytes()).hexdigest()
        experiment = root / 'experiment'
        experiment.mkdir()
        (experiment / 'experiment.json').write_text(json.dumps(dict(status='completed', source_sha256=sources)))
        return experiment

    def test_only_the_same_completed_workload_source_can_be_replayed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            experiment = self.fixture(root)
            with patch('replay.ROOT', root), patch('replay.workloads.source_hashes',
                    return_value={'src/main/application.kt': 'original-application'}):
                validate_sources(experiment)
                (root / 'observability/run.py').write_text('different measurement implementation')
                with self.assertRaisesRegex(ValueError, 'observability/run.py'):
                    validate_sources(experiment)

    def test_changed_application_cannot_pass_ci_using_old_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            experiment = self.fixture(root)
            with patch('replay.ROOT', root), patch('replay.workloads.source_hashes',
                    return_value={'src/main/application.kt': 'changed-application'}):
                with self.assertRaisesRegex(ValueError, 'src/main/application.kt'):
                    validate_sources(experiment)


if __name__ == '__main__':
    unittest.main()
