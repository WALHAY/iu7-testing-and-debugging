import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from monitor import checkpoint, wait_for_samples


class FinalSamplesTest(unittest.TestCase):
    def test_completed_workload_stays_alive_until_final_sample_release(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            env = dict(os.environ, LAB06_RESULTS_DIR=str(folder))
            process = subprocess.Popen(['sh', str(Path(__file__).with_name('k6-hold.sh')),
                                        sys.executable, '-c', 'raise SystemExit(7)'], env=env)
            try:
                deadline = time.monotonic() + 5
                while not (folder / 'k6-exit-code').exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual((folder / 'k6-exit-code').read_text().strip(), '7')
                self.assertIsNone(process.poll())
                (folder / 'k6-release').touch()
                self.assertEqual(process.wait(timeout=5), 7)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)

    def test_sampling_waits_for_every_component_after_workload_end(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'resources.jsonl'
            process = Mock()
            process.poll.return_value = None
            rows = {'app': dict(time=12), 'k6': dict(time=9), 'monitor': dict(time=12)}
            checkpoint(output, rows, [])

            def advance(_):
                rows['k6']['time'] = 13
                checkpoint(output, rows, [])

            with patch('monitor.time.sleep', side_effect=advance) as sleep:
                wait_for_samples(process, output, 10, rows)
            sleep.assert_called_once()
            self.assertEqual(json.loads(output.with_suffix('.checkpoint.json').read_text())['samples']['k6']['time'], 13)

    def test_missing_final_component_is_a_measurement_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'resources.jsonl'
            process = Mock()
            process.poll.return_value = None
            checkpoint(output, {'app': dict(time=12)}, [])
            with self.assertRaisesRegex(RuntimeError, 'k6'):
                wait_for_samples(process, output, 10, {'app', 'k6'}, timeout=.01)

    def test_monitor_errors_cannot_pass_final_sample_synchronization(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'resources.jsonl'
            process = Mock()
            process.poll.return_value = None
            checkpoint(output, {'app': dict(time=12)}, ['Docker stats failed'])
            with self.assertRaisesRegex(RuntimeError, 'Docker stats failed'):
                wait_for_samples(process, output, 10, {'app'})


if __name__ == '__main__':
    unittest.main()
