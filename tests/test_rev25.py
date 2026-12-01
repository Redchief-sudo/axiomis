"""Rev.2.5: launch-independent provenance and low-cost dynamic import checks."""
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.store import SCHEMA_VERSION, source_fingerprint


class Rev25Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'axiomis'
        shutil.copytree(ROOT, self.root, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        (self.root / 'history.csv').write_text('timestamp,price,volume\n' + ''.join(
            f'2026-01-01T00:{i:02d}:00Z,{100+i},{100+i*25}\n' for i in range(18)))

    def run_python(self, args):
        return subprocess.run([sys.executable, *args], cwd=self.root,
                              text=True, capture_output=True, timeout=20)

    def test_launch_script_can_resume_cli_and_vice_versa(self):
        script = self.root / 'run_backtest.py'
        script.write_text('import main\nmain.replay("history.csv", "ledger.sqlite", max_bars=3)\n')
        cli = ['main.py', '--csv', 'history.csv', '--db', 'ledger.sqlite', '--max-bars', '3']
        a = self.run_python(cli)
        self.assertEqual(a.returncode, 0, a.stderr)
        b = self.run_python(['run_backtest.py'])
        self.assertEqual(b.returncode, 0, b.stderr)
        script.write_text('import main\nmain.replay("history.csv", "ledger.sqlite", max_bars=3)\nprint("format changed")\n')
        c = self.run_python(['run_backtest.py'])
        self.assertEqual(c.returncode, 0, c.stderr)
        d = self.run_python(cli)
        self.assertEqual(d.returncode, 0, d.stderr)
        with sqlite3.connect(self.root / 'ledger.sqlite') as db:
            self.assertEqual(db.execute('SELECT MAX(sequence) FROM observations').fetchone()[0], 12)

    def test_launcher_only_helper_does_not_change_fingerprint(self):
        (self.root / 'plot_helper.py').write_text('STYLE = "basic"\n')
        (self.root / 'run_backtest.py').write_text('import plot_helper\nfrom main import replay\nreplay("history.csv", "ledger.sqlite", max_bars=3)\n')
        start = self.run_python(['run_backtest.py'])
        self.assertEqual(start.returncode, 0, start.stderr)
        (self.root / 'plot_helper.py').write_text('STYLE = "new"\n')
        resumed = self.run_python(['main.py', '--csv', 'history.csv', '--db', 'ledger.sqlite', '--max-bars', '3'])
        self.assertEqual(resumed.returncode, 0, resumed.stderr)

    def test_runtime_helper_edit_invalidates_resume(self):
        (self.root / 'helpers.py').write_text('SIGNAL = 1\n')
        entry = self.root / 'main.py'
        entry.write_text('import helpers\n' + entry.read_text())
        a = self.run_python(['main.py', '--csv', 'history.csv', '--db', 'ledger.sqlite', '--max-bars', '3'])
        self.assertEqual(a.returncode, 0, a.stderr)
        before = source_fingerprint(self.root)
        (self.root / 'helpers.py').write_text('SIGNAL = 2\n')
        self.assertNotEqual(before, source_fingerprint(self.root))
        b = self.run_python(['main.py', '--csv', 'history.csv', '--db', 'ledger.sqlite', '--max-bars', '3'])
        self.assertEqual(b.returncode, 2)
        self.assertIn('different schema, source, or configuration', b.stderr)

    def test_late_import_still_refused_before_bar_commit(self):
        (self.root / 'late_helper.py').write_text('VALUE = 1\n')
        script = ('import main\n'
                  'original = main.build_features\n'
                  'def injected(bar):\n'
                  '    import late_helper\n'
                  '    return original(bar)\n'
                  'main.build_features = injected\n'
                  'try:\n'
                  '    main.replay("history.csv", "ledger.sqlite", max_bars=1)\n'
                  'except RuntimeError as exc:\n'
                  '    assert "Runtime source or imported modules changed" in str(exc), str(exc)\n'
                  'else:\n'
                  '    raise AssertionError("late import not refused")\n')
        out = self.run_python(['-c', script])
        self.assertEqual(out.returncode, 0, out.stderr)
        with sqlite3.connect(self.root / 'ledger.sqlite') as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observations').fetchone()[0], 0)

    def test_no_per_bar_source_fingerprint(self):
        from unittest.mock import patch
        from main import replay
        csv = self.root / 'history.csv'
        db = self.root / 'inside.sqlite'
        from core.store import source_fingerprint as original
        with patch('core.store.source_fingerprint', wraps=original) as spy:
            replay(csv, db, max_bars=15)
            self.assertEqual(spy.call_count, 1)

    def test_schema_bumped(self):
        self.assertEqual(SCHEMA_VERSION, '7')


if __name__ == '__main__':
    unittest.main()
