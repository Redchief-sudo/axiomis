"""Rev.2.4 regression tests: loaded dependencies and effective reflexivity gate."""
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.config import Config
from core.store import SCHEMA_VERSION, source_fingerprint


class Rev24Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'axiomis'
        shutil.copytree(Path(__file__).resolve().parents[1], self.root,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))

    def run_python(self, script):
        return subprocess.run([sys.executable, '-c', script], cwd=self.root,
                              text=True, capture_output=True, timeout=15)

    def write_csv(self):
        csv = self.root / 'history.csv'
        csv.write_text('timestamp,price,volume\n' + ''.join(
            f'2026-01-01T00:{i:02d}:00Z,{100+i},{100+i*25}\n' for i in range(15)))
        return csv

    def test_invalid_reflexivity_settings_refused_and_valid_settings_accepted(self):
        with self.assertRaisesRegex(ValueError, 'reflexivity cutoff times scale'):
            Config(reflexivity_cutoff='0.70')
        with self.assertRaisesRegex(ValueError, 'reflexivity cutoff times scale'):
            Config(reflexivity_cutoff='0.80', reflexivity_scale='1.3')
        with self.assertRaisesRegex(ValueError, 'reflexivity cutoff times scale'):
            Config(reflexivity_cutoff='0.80', early_trend_volume_ratio='1.20')
        Config(reflexivity_cutoff='0.71')
        Config()

    def test_imported_top_level_helper_changes_fingerprint_and_refuses_resume(self):
        self.write_csv()
        (self.root / 'helpers.py').write_text('def signal():\n    return 1\n')
        original = (self.root / 'main.py').read_text()
        (self.root / 'main.py').write_text('import helpers\n' + original)
        script = "from main import replay; replay('history.csv','ledger.sqlite',max_bars=4)"
        self.assertEqual(self.run_python(script).returncode, 0)
        before = self.run_python('from main import replay; from core.store import source_fingerprint; print(source_fingerprint())')
        self.assertEqual(before.returncode, 0)
        (self.root / 'helpers.py').write_text('def signal():\n    return 2\n')
        after = self.run_python('from main import replay; from core.store import source_fingerprint; print(source_fingerprint())')
        self.assertEqual(after.returncode, 0)
        self.assertNotEqual(before.stdout, after.stdout)
        refused = self.run_python(script)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('different schema, source, or configuration', refused.stderr)
        with sqlite3.connect(self.root / 'ledger.sqlite') as db:
            self.assertEqual(db.execute('SELECT MAX(sequence) FROM observations').fetchone()[0], 4)

    def test_unimported_scratch_does_not_invalidate_existing_ledger(self):
        self.write_csv()
        run = "from main import replay; replay('history.csv','ledger.sqlite',max_bars=3)"
        self.assertEqual(self.run_python(run).returncode, 0)
        (self.root / 'scratch_analysis.py').write_text('test_value=9\n')
        (self.root / 'notebooks').mkdir()
        (self.root / 'notebooks' / 'experiment.py').write_text('test_value=10\n')
        self.assertEqual(self.run_python(run).returncode, 0)
        with sqlite3.connect(self.root / 'ledger.sqlite') as db:
            self.assertEqual(db.execute('SELECT MAX(sequence) FROM observations').fetchone()[0], 6)

    def test_late_dynamic_import_fails_before_bar_commit(self):
        self.write_csv()
        (self.root / 'late_helper.py').write_text('VALUE = 1\n')
        script = '''import main
original = main.build_features
def injected(bar):
    import late_helper
    return original(bar)
main.build_features = injected
try:
    main.replay('history.csv', 'ledger.sqlite', max_bars=1)
except RuntimeError as exc:
    assert 'Runtime source or imported modules changed' in str(exc), str(exc)
else:
    raise AssertionError('late module import went undetected')
'''
        proc = self.run_python(script)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with sqlite3.connect(self.root / 'ledger.sqlite') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observations').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT end_sequence,status FROM replay_inputs').fetchone(),
                             (0, 'IN_PROGRESS'))

    def test_entrypoint_and_nested_runtime_changes_also_detected(self):
        initial = source_fingerprint(self.root)
        target = self.root / 'agents' / 'momentum_agent.py'
        target.write_text(target.read_text() + '\n# modified\n')
        self.assertNotEqual(initial, source_fingerprint(self.root))

    def test_schema_version(self):
        self.assertEqual(SCHEMA_VERSION, '7')


if __name__ == '__main__':
    unittest.main()
