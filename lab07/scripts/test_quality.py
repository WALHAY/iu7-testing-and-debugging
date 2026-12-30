import contextlib
import importlib.util
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('quality', PROJECT / 'scripts/quality-check.py')
quality = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quality)


class MetricsGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            cls.python = quality.tools_python(PROJECT, Path(directory) / 'install.log')

    def analyze(self, source, extra=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'src/main/kotlin/Fixture.kt'
            path.parent.mkdir(parents=True)
            path.write_text(source, encoding='utf-8')
            for name, content in (extra or {}).items():
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding='utf-8')
            output = root / 'reports'
            result = subprocess.run([str(self.python), str(PROJECT / 'scripts/kotlin-metrics.py'),
                                     '--root', str(root), '--output', str(output)], capture_output=True, text=True)
            self.assertTrue((output / 'metrics.json').exists(), result.stderr)
            return result.returncode, json.loads((output / 'metrics.json').read_text()), ET.parse(output / 'metrics.xml')

    def decisions(self, branches):
        statements = '\n'.join(f'  if (value == {number}) return {number}' for number in range(branches))
        return f'fun decisions(value: Int): Int {{\n{statements}\n  return -1\n}}\n'

    def test_complexity_ten_is_allowed(self):
        code, report, junit = self.analyze(self.decisions(9))
        self.assertEqual(code, 0)
        self.assertEqual(report['summary']['max_cc'], 10)
        self.assertIsNone(junit.find('.//failure'))

    def test_complexity_eleven_blocks_and_reports_the_function(self):
        code, report, junit = self.analyze(self.decisions(10))
        self.assertEqual(code, 1)
        self.assertEqual(report['summary']['max_cc'], 11)
        self.assertEqual(report['violations'][0]['name'], 'decisions')
        case = junit.find('.//testcase[failure]')
        self.assertEqual(case.get('file'), 'src/main/kotlin/Fixture.kt')
        failure = case.find('failure')
        self.assertEqual(failure.get('message'), 'src/main/kotlin/Fixture.kt:1 decisions: CC=11 > 10')
        self.assertEqual(failure.text, failure.get('message'))

    def test_backtick_names_comments_and_raw_strings_are_understood(self):
        source = ('// if && || when\nfun `тест с пробелами`(): String {\n'
                  '  /* if (false) while (true) */\n'
                  '  return """if (x && y) { when (x) { 0 -> false } }"""\n}\n')
        code, report, _ = self.analyze(source)
        self.assertEqual(code, 0)
        self.assertEqual(report['summary']['functions'], 1)
        self.assertEqual(report['functions'][0]['name'], '`тест с пробелами`')
        self.assertEqual(report['summary']['max_cc'], 1)
        self.assertEqual(report['functions'][0]['halstead']['N2'], 3)

    def test_halstead_counts_and_derived_measures_for_a_known_function(self):
        code, report, _ = self.analyze('fun sum(a: Int, b: Int): Int { return a + b }\n')
        self.assertEqual(code, 0)
        h = report['functions'][0]['halstead']
        # KotlinReader attributes the signature (including "sum") to the function:
        # operands are sum x1, a x2, b x2 and Int x3.
        self.assertEqual((h['n1'], h['n2'], h['N1'], h['N2']), (8, 4, 10, 8))
        self.assertAlmostEqual(h['volume'], 18 * math.log2(12), places=5)
        self.assertAlmostEqual(h['difficulty'], (8 / 2) * (8 / 4), places=5)
        self.assertAlmostEqual(h['effort'], (18 * math.log2(12)) * ((8 / 2) * (8 / 4)), places=5)
        self.assertGreater(h['time'], 0)
        self.assertGreater(h['bugs'], 0)

    def test_main_test_bdd_and_all_modules_are_in_scope(self):
        extra = {f'{name}/Fixture.kt': 'fun extra() = 1\n' for name in (
            'src/test/kotlin', 'src/e2e/kotlin', 'layers/business-logic/src/main/kotlin',
            'layers/data-access/src/main/kotlin', 'layers/ui/src/main/kotlin')}
        code, report, _ = self.analyze('fun main() = 1\n', extra)
        self.assertEqual(code, 0)
        self.assertEqual(report['summary']['files'], 6)
        self.assertEqual(report['summary']['functions'], 6)


class QualityDiagnosticsTest(unittest.TestCase):
    def test_failed_command_output_is_visible_and_safe_for_junit(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            log = output / 'stage.log'
            log.write_text('Предыдущая проверка прошла\n', encoding='utf-8')
            detail = 'Fixture.kt:3:14 CyclomaticComplexMethod'
            colored = f'\x1b[33m{detail}\x1b[0m\x07'
            command = [sys.executable, '-c', f'print({colored!r}); raise SystemExit(1)']

            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                code = quality.run(command, output, log)

            self.assertEqual(code, 1)
            self.assertEqual(stderr.getvalue().splitlines()[-1], detail)
            self.assertNotIn('Предыдущая проверка', stderr.getvalue())
            self.assertIn(colored, log.read_text(encoding='utf-8'))
            quality.write_junit(output, [('Detekt', code)], 1)
            failure = ET.parse(output / 'quality.xml').find('.//failure')
            self.assertEqual(failure.text.splitlines()[-1], detail)


class IndexHookTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name) / 'repo with spaces'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Lab07 test')
        self.git('config', 'user.email', 'lab07@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'core.hooksPath', '.githooks')
        for name in ('.githooks/pre-commit', 'scripts/pre-commit.py'):
            target = self.repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(PROJECT / name, target)
        (self.repo / '.githooks/pre-commit').chmod(0o755)
        checker = self.repo / 'scripts/quality-check.sh'
        checker.write_text('#!/usr/bin/env python3\nfrom pathlib import Path\n'
                           'raise SystemExit(int("BROKEN" in Path("Sample.kt").read_text()))\n')
        checker.chmod(0o755)
        self.source = self.repo / 'Sample.kt'
        self.source.write_text('GOOD initial\n')
        self.git('add', '.')
        self.git('commit', '--no-verify', '-qm', 'fixture')

    def git(self, *arguments, check=True):
        result = subprocess.run(['git', *arguments], cwd=self.repo, capture_output=True, text=True)
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_broken_index_is_rejected_despite_fixed_unstaged_worktree(self):
        before = self.git('rev-parse', 'HEAD').stdout
        self.source.write_text('BROKEN staged\n')
        self.git('add', 'Sample.kt')
        self.source.write_text('GOOD unstaged\n')
        result = self.git('commit', '-qm', 'must fail', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout, before)
        self.assertEqual(self.source.read_text(), 'GOOD unstaged\n')
        self.assertEqual(self.git('show', ':Sample.kt').stdout, 'BROKEN staged\n')
        self.assertEqual(self.git('stash', 'list').stdout, '')

    def test_clean_index_passes_and_unstaged_errors_are_left_untouched(self):
        self.source.write_text('GOOD staged\n')
        self.git('add', 'Sample.kt')
        self.source.write_text('BROKEN unstaged\n')
        self.git('commit', '-qm', 'staged snapshot passes')
        self.assertEqual(self.git('show', 'HEAD:Sample.kt').stdout, 'GOOD staged\n')
        self.assertEqual(self.source.read_text(), 'BROKEN unstaged\n')

    def test_native_no_verify_bypasses_the_hook(self):
        self.source.write_text('BROKEN staged\n')
        self.git('add', 'Sample.kt')
        self.git('commit', '--no-verify', '-qm', 'explicit bypass')
        self.assertEqual(self.git('show', 'HEAD:Sample.kt').stdout, 'BROKEN staged\n')
        self.assertFalse((self.repo / '.git/lab07/pre-commit').exists())

    def test_hook_requires_quality_tooling_in_the_index(self):
        self.git('rm', '--cached', 'scripts/quality-check.sh')
        result = self.git('commit', '-qm', 'missing staged checker', check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('missing from the index', result.stderr)


if __name__ == '__main__':
    unittest.main()
