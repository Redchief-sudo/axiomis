"""SQLite replay ledger; one database transaction per observation and process lock."""
import fcntl
import hashlib
import ast
import importlib.util
import json
import sys
import sqlite3
from datetime import datetime, timezone
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

SCHEMA_VERSION = '7'
# Runtime entrypoint and packages plus all imported local modules. Unimported
# research scripts stay excluded; late-loaded local modules fail closed.
RUNTIME_PACKAGES = ('agents', 'core', 'data', 'execution', 'intelligence', 'meta', 'risk')
SCHEMA = '''
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS observations (
    sequence INTEGER PRIMARY KEY, timestamp TEXT NOT NULL UNIQUE,
    price TEXT NOT NULL, volume TEXT NOT NULL, state TEXT NOT NULL,
    reflexivity TEXT NOT NULL, decision TEXT NOT NULL,
    equity TEXT NOT NULL, peak_equity TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sequence INTEGER NOT NULL REFERENCES observations(sequence),
    timestamp TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('buy','sell')),
    quantity TEXT NOT NULL, price TEXT NOT NULL, fee TEXT NOT NULL,
    realized_pnl TEXT NOT NULL, reason TEXT NOT NULL,
    UNIQUE(sequence, side)
);
CREATE TABLE IF NOT EXISTS replay_inputs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    total_input_bars INTEGER NOT NULL CHECK(total_input_bars >= 0),
    start_sequence INTEGER NOT NULL CHECK(start_sequence >= 0),
    end_sequence INTEGER NOT NULL CHECK(end_sequence >= start_sequence),
    status TEXT NOT NULL CHECK(status IN ('IN_PROGRESS','COMPLETED'))
);
CREATE TABLE IF NOT EXISTS events (
    sequence INTEGER NOT NULL REFERENCES observations(sequence),
    event_type TEXT NOT NULL, reason TEXT NOT NULL,
    PRIMARY KEY(sequence, event_type)
);
'''


def dec(value):
    return Decimal(str(value))


def config_fingerprint(config):
    values = {k: (str(v.normalize()) if isinstance(v, Decimal) else v)
              for k, v in asdict(config).items()}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


EXCLUDED_MODULE_DIRS = frozenset({
    'tests', 'test', 'venv', '.venv', 'env', '.env', 'notebooks',
    'notebook', '__pycache__', '.git', '.tox', '.mypy_cache',
})


def _project_module_paths(root):
    """Find loaded project files, excluding the invoking __main__ script.

    The complete set is taken at ledger initialization. New modules loaded
    during replay are detected by comparing this set, without reading files.
    """
    paths = set()
    for name, module in tuple(sys.modules.items()):
        if name == '__main__':
            continue
        location = getattr(module, '__file__', None)
        if not isinstance(location, str):
            continue
        path = Path(location).resolve()
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        if any(part in EXCLUDED_MODULE_DIRS for part in relative.parts):
            continue
        if path.suffix == '.pyc':
            try:
                path = Path(importlib.util.source_from_cache(str(path))).resolve()
            except ValueError as exc:
                raise RuntimeError(f'Unverifiable imported project module: {relative}') from exc
        if path.suffix != '.py' or not path.is_file():
            raise RuntimeError(f'Unverifiable imported project module: {relative}')
        paths.add(path)
    return frozenset(paths)


def _runtime_sources(root):
    """Hash all runtime packages and statically reachable project imports.

    An unrelated launcher may import arbitrary tools from the project root;
    these must not affect replay identity. Instead follow the import graph
    starting at the actual replay entrypoint and package files.
    """
    entrypoint = root / 'main.py'
    if not entrypoint.is_file():
        raise RuntimeError('Missing runtime entrypoint: main.py')
    sources = {entrypoint.resolve()}
    for package in RUNTIME_PACKAGES:
        directory = root / package
        if not directory.is_dir():
            raise RuntimeError(f'Missing runtime package: {package}')
        sources.update(file.resolve() for file in directory.rglob('*.py')
                       if file.is_file() and '__pycache__' not in file.relative_to(directory).parts)
    queue = list(sources)
    while queue:
        file = queue.pop()
        try:
            tree = ast.parse(file.read_bytes(), filename=str(file))
        except (SyntaxError, UnicodeError) as exc:
            raise RuntimeError(f'Cannot fingerprint invalid runtime module: {file}') from exc
        candidates = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                candidates.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    # Resolve relative imports from package ancestry.
                    relative = file.relative_to(root)
                    package_parts = list(relative.parts[:-1])
                    if node.level > len(package_parts):
                        continue
                    prefix = package_parts[:len(package_parts) - node.level + 1]
                    if node.module:
                        prefix += node.module.split('.')
                    base = '.'.join(prefix)
                else:
                    base = node.module or ''
                if base:
                    candidates.add(base)
                for alias in node.names:
                    if alias.name != '*':
                        candidates.add(f'{base}.{alias.name}' if base else alias.name)
        for name in candidates:
            parts = name.split('.')
            if not all(part.isidentifier() for part in parts):
                continue
            candidate = root.joinpath(*parts)
            options = [candidate.with_suffix('.py'), candidate / '__init__.py']
            for target in options:
                if not target.is_file():
                    continue
                target = target.resolve()
                try:
                    rel = target.relative_to(root)
                except ValueError:
                    continue
                if any(part in EXCLUDED_MODULE_DIRS for part in rel.parts):
                    continue
                if target not in sources:
                    sources.add(target)
                    queue.append(target)
    return frozenset(sources)


def source_fingerprint(root=None):
    """Fingerprint reproducible engine dependencies, independent of launcher.

    Imports statically reachable from main.py and the runtime packages are
    included; unrelated project scripts and launcher-only dependencies are not.
    Dynamic imports made *after* initialization are refused by the ledger.
    Monkey-patching or other in-memory code replacement is not supported.
    """
    root = Path(root).resolve() if root is not None else Path(__file__).resolve().parents[1]
    sha = hashlib.sha256()
    for file in sorted(_runtime_sources(root), key=lambda p: p.relative_to(root).as_posix()):
        sha.update(file.relative_to(root).as_posix().encode() + b'\0')
        sha.update(file.read_bytes())
    return sha.hexdigest()


class Ledger:
    def __init__(self, db_path, config, input_hash):
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lockfile = open(str(path) + '.lock', 'a+b')
        self.db = None
        try:
            try:
                fcntl.flock(self.lockfile.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('Replay database is already in use') from exc
            self.db = sqlite3.connect(path, timeout=0, isolation_level='DEFERRED')
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA synchronous=FULL')
            self.db.executescript(SCHEMA)
            self._module_paths = _project_module_paths(Path(__file__).resolve().parents[1])
            self._module_names = frozenset(sys.modules)
            expected = {'schema_version': SCHEMA_VERSION, 'config_hash': config_fingerprint(config),
                        'source_hash': source_fingerprint()}
            found = dict(self.db.execute('SELECT key, value FROM meta'))
            if found:
                if any(found.get(k) != v for k, v in expected.items()):
                    raise ValueError('Existing ledger has different schema, source, or configuration; use a new --db')
            else:
                if self.last_sequence() or self.db.execute('SELECT COUNT(*) FROM fills').fetchone()[0]:
                    raise ValueError('Existing ledger has missing metadata')
                with self.db:
                    initial = {'cash': str(config.starting_cash), 'qty': '0', 'entry_price': '0',
                               'entry_fee': '0', 'realized_pnl': '0', 'peak_equity': str(config.starting_cash),
                               'pending': '', 'pending_reason': '', 'risk_status': 'ACTIVE',
                               'input_hash': input_hash, **expected}
                    self.db.executemany('INSERT INTO meta(key,value) VALUES (?,?)', initial.items())
        except BaseException:
            self.close()
            raise

    def assert_runtime_source_unchanged(self):
        # Comparing module names is cheap; resolve paths only when imports
        # actually change. No source-file reads occur inside the bar loop.
        names = frozenset(sys.modules)
        if names == self._module_names:
            return
        current = _project_module_paths(Path(__file__).resolve().parents[1])
        if current != self._module_paths:
            raise RuntimeError('Runtime source or imported modules changed during replay; new --db required')
        self._module_names = names

    def begin_input_record(self, input_hash, input_bars, last_sequence):
        # Start only after the persisted prefix and runtime compatibility have been verified.
        with self.db:
            cursor = self.db.execute(
                'INSERT INTO replay_inputs(recorded_at,input_hash,total_input_bars,start_sequence,end_sequence,status) '
                'VALUES (?,?,?,?,?,?)',
                (datetime.now(timezone.utc).isoformat(), input_hash, input_bars,
                 last_sequence, last_sequence, 'IN_PROGRESS'))
        return cursor.lastrowid

    def advance_input_record(self, record_id, sequence):
        # Called inside the SAME transaction as the observation and account changes.
        cursor = self.db.execute('UPDATE replay_inputs SET end_sequence=? WHERE id=? AND status=?',
                                 (sequence, record_id, 'IN_PROGRESS'))
        if cursor.rowcount != 1:
            raise RuntimeError('Missing or completed replay input record')

    def complete_input_record(self, record_id):
        cursor = self.db.execute('UPDATE replay_inputs SET status=? WHERE id=? AND status=?',
                                 ('COMPLETED', record_id, 'IN_PROGRESS'))
        if cursor.rowcount != 1:
            raise RuntimeError('Missing replay input record at completion')

    def get(self, key):
        result = self.db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        if result is None:
            raise RuntimeError(f'Missing ledger meta: {key}')
        return result[0]

    def set(self, key, value):
        cursor = self.db.execute('UPDATE meta SET value=? WHERE key=?', (str(value), key))
        if cursor.rowcount != 1:
            raise RuntimeError(f'Missing ledger meta on update: {key}')

    def last_sequence(self):
        return self.db.execute('SELECT COALESCE(MAX(sequence),0) FROM observations').fetchone()[0]

    def assert_prefix(self, bars):
        """Permit append-only data, reject changed or removed processed observations."""
        for seq, timestamp, price, volume in self.db.execute(
                'SELECT sequence,timestamp,price,volume FROM observations ORDER BY sequence'):
            if seq > len(bars) or (bars[seq-1].timestamp != timestamp
                                  or bars[seq-1].price != dec(price)
                                  or bars[seq-1].volume != dec(volume)):
                raise ValueError('Ledger observations do not match input data prefix')

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        if getattr(self, 'lockfile', None) is not None:
            fcntl.flock(self.lockfile.fileno(), fcntl.LOCK_UN)
            self.lockfile.close()
            self.lockfile = None
