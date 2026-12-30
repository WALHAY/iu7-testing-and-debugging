import gzip
import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from artifacts import default_destination, file_digest, preserve, restore, verify


class RawArtifactTest(unittest.TestCase):
    def fixture(self, root):
        stage = root / 'checkout/artifacts/42/observability'
        run = stage / 'raw/experiment-test/soak20-tracing'
        run.mkdir(parents=True)
        (run / 'traces.jsonl.gz').write_bytes(gzip.compress(b'full OTLP trace\n' * 100))
        (run / 'requests.json').write_text('all HTTP events\n' * 1000)
        (run / 'app.log').write_bytes(b'complete log\n' * 4000)
        (run / 'run.json').write_text('{"status":"failed","error":"probe"}')
        (run.parent / 'experiment.json').write_text('{"status":"completed"}')
        (stage / 'report').mkdir()
        return stage

    def test_full_data_survives_checkout_deletion_with_verifiable_checksums(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self.fixture(root)
            before = {p.relative_to(stage / 'raw').as_posix(): file_digest(p)
                      for p in (stage / 'raw').rglob('*') if p.is_file()}
            manifest = preserve(stage, root / 'persistent')
            self.assertEqual(before, {item['path']: item['sha256'] for item in manifest['files']})
            self.assertEqual(before, {p.relative_to(stage / 'raw').as_posix(): file_digest(p)
                                      for p in (stage / 'raw').rglob('*') if p.is_file()})
            self.assertFalse((stage / 'diagnostics/experiment-test/soak20-tracing/requests.json').exists())
            self.assertLess((stage / 'diagnostics/experiment-test/soak20-tracing/app.log').stat().st_size, 17 * 1024)
            saved_manifest = root / 'raw-archive.json'
            shutil.copyfile(stage / 'raw-archive.json', saved_manifest)
            self.assertEqual(json.loads((stage / 'report/raw-archive.json').read_text()), manifest)
            shutil.rmtree(root / 'checkout')
            self.assertEqual(verify(saved_manifest), manifest)
            with tarfile.open(manifest['path']) as archive:
                events = archive.extractfile('experiment-test/soak20-tracing/requests.json').read()
            self.assertEqual(events, ('all HTTP events\n' * 1000).encode())

    def test_corrupted_raw_archive_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self.fixture(root)
            manifest = preserve(stage, root / 'persistent')
            with Path(manifest['path']).open('ab') as stream:
                stream.write(b'corruption')
            with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
                verify(stage / 'raw-archive.json')

    def test_restore_preserves_every_file_and_refuses_to_overwrite_existing_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self.fixture(root)
            manifest = preserve(stage, root / 'persistent')
            output = root / 'restored'
            experiment = restore(stage / 'raw-archive.json', output)
            self.assertEqual(experiment.name, 'experiment-test')
            for item in manifest['files']:
                self.assertEqual(file_digest(output / item['path']), item['sha256'])
            with self.assertRaisesRegex(ValueError, 'must be empty'):
                restore(stage / 'raw-archive.json', output)

    def test_restore_cannot_write_outside_its_output_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / 'unsafe.tar.gz'
            with tarfile.open(archive_path, 'w:gz') as archive:
                member = tarfile.TarInfo('../outside')
                member.size = 1
                archive.addfile(member, io.BytesIO(b'x'))
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps(dict(status='preserved', path=str(archive_path),
                sha256=file_digest(archive_path), files=[dict(path='../outside', bytes=1,
                sha256=hashlib.sha256(b'x').hexdigest())])))
            with self.assertRaisesRegex(ValueError, 'Unsafe raw archive path'):
                restore(manifest, root / 'restored')
            self.assertFalse((root / 'outside').exists())

    def test_archive_failure_retains_source_and_records_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self.fixture(root)
            with patch('artifacts.tarfile.TarFile.add', side_effect=OSError('archive write failed')):
                with self.assertRaisesRegex(OSError, 'archive write failed'):
                    preserve(stage, root / 'persistent')
            self.assertEqual(json.loads((stage / 'raw-archive.json').read_text())['status'], 'failed')
            self.assertTrue((stage / 'raw/experiment-test/soak20-tracing/traces.jsonl.gz').exists())
            self.assertEqual(list((root / 'persistent').iterdir()), [])

    def test_ci_archive_cannot_be_written_inside_cleaned_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = self.fixture(root)
            with patch.dict(os.environ, {'CI': 'true', 'CI_PROJECT_DIR': str(root / 'checkout')}):
                with self.assertRaisesRegex(ValueError, 'outside'):
                    preserve(stage, root / 'checkout/measurements')

    def test_default_shell_runner_destination_is_outside_builds(self):
        with patch.dict(os.environ, {'CI_BUILDS_DIR': '/tmp/lab06-runner/builds'}, clear=True):
            self.assertEqual(default_destination(), Path('/tmp/lab06-runner/measurements/lab06/ci').resolve())


if __name__ == '__main__':
    unittest.main()
