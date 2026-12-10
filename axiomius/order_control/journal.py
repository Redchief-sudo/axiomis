"""Rev.5.1: durable, read-only broker execution-intent journal.

This module never submits/cancels broker orders. Its records are locally authored
intents and read-only broker observations; neither is a broker execution receipt.

Legacy OBSERVED records carry fill IDs and a total. New records carry an exact
quantity for each ID. Positive legacy fills remain readable with unknown
individual quantities. A fresh broker observation cannot backfill that history.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import sqlite3
import secrets
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone, timedelta

from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException, Inexact, localcontext
from pathlib import Path

from broker.market_data import stock_symbol
from broker.integrity import order_id_key, reconcile_order_fills
from broker.port import BrokerError, BrokerPort, Order, OrderOutcomeUnknown, OrderRequest


class IntentIntegrityError(RuntimeError):
    """An operation cannot be justified by durable state and broker evidence."""


class IntentBusy(IntentIntegrityError):
    """An operator or another process holds the journal lock."""


def _utc_checkpoint(value: str) -> datetime:
    from broker.market_data import broker_time
    try:
        return broker_time(value)
    except Exception as exc:
        raise IntentIntegrityError('Invalid discovery checkpoint timestamp') from exc

def _checkpoint_text(instant: datetime) -> str:
    if not isinstance(instant, datetime) or instant.tzinfo is None or instant.utcoffset() is None:
        raise IntentIntegrityError('Discovery checkpoint requires an aware instant')
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')

@dataclass(frozen=True)
class IntentRecord:
    client_order_id: str
    symbol: str
    side: str
    quantity: Decimal
    order_type: str
    time_in_force: str
    status: str
    broker_order_id: str | None
    observed_filled_quantity: Decimal
    revision: int
    replaced_by_order_id: str | None = None


@dataclass(frozen=True)
class ObservedFill:
    broker_order_id: str
    quantity: Decimal | None


@dataclass(frozen=True)
class ObservationEvidence:
    fills: dict[str, ObservedFill]
    replacement_predecessors: dict[str, str]


def _bind_replacement_predecessor(recorded: dict[str, str], broker_id: str,
                                  predecessor: object, successor: str | None) -> None:
    order_key = order_id_key(broker_id)
    if predecessor is not None:
        if (not isinstance(predecessor, str) or not predecessor or predecessor != predecessor.strip()
                or order_id_key(predecessor) == order_key
                or successor is not None and order_id_key(predecessor) == order_id_key(successor)):
            raise IntentIntegrityError('Invalid replacement predecessor identity')
        predecessor = order_id_key(predecessor)
    if order_key in recorded and recorded[order_key] != predecessor:
        raise IntentIntegrityError('Recorded replacement predecessor changed or disappeared')
    if predecessor is not None:
        recorded[order_key] = predecessor


def _canonical_decimal(value: Decimal) -> str:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError('Money/quantity requires finite Decimal')
    # Fixed-point formatting preserves every digit independent of context precision.
    text = format(value, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _digest(prev: str, revision: int, client_id: str, action: str, detail: str) -> str:
    raw = json.dumps([prev, revision, client_id, action, detail], separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _validated_fill_ids(fill_ids: object, filled: Decimal) -> set[str]:
    if (not isinstance(fill_ids, list)
            or any(not isinstance(fill_id, str) or not fill_id for fill_id in fill_ids)):
        raise IntentIntegrityError('Invalid observed fill IDs')
    unique_ids = set(fill_ids)
    if len(unique_ids) != len(fill_ids):
        raise IntentIntegrityError('Duplicate observed fill ID')
    if bool(unique_ids) != (filled > 0):
        raise IntentIntegrityError('Observed fill IDs disagree with filled quantity')
    return unique_ids


def _validated_fill_quantities(
    fills: Iterable[tuple[str, Decimal]], filled: Decimal,
) -> dict[str, Decimal]:
    quantities: dict[str, Decimal] = {}
    for activity_id, quantity in fills:
        if not isinstance(activity_id, str) or not activity_id:
            raise IntentIntegrityError('Invalid observed fill IDs')
        if activity_id in quantities:
            raise IntentIntegrityError('Duplicate observed fill ID')
        if not isinstance(quantity, Decimal) or not quantity.is_finite() or quantity <= 0:
            raise IntentIntegrityError('Invalid observed fill quantity')
        quantities[activity_id] = quantity
    with localcontext() as quantity_math:
        quantity_math.traps[Inexact] = True
        if sum(quantities.values(), Decimal(0)) != filled:
            raise IntentIntegrityError('Observed fill quantities disagree with filled quantity')
    return quantities


def _read_observed_fills(evidence: dict, filled: Decimal) -> Mapping[str, Decimal | None]:
    if 'fills' not in evidence:
        # Legacy observations establish ownership and a cumulative quantity.
        # A later broker response cannot establish what each fill used to be.
        return dict.fromkeys(_validated_fill_ids(evidence['fill_ids'], filled))
    rows = evidence['fills']
    if not isinstance(rows, list):
        raise IntentIntegrityError('Invalid observed fill quantities')
    fills = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 2 or not isinstance(row[1], str):
            raise IntentIntegrityError('Invalid observed fill quantity record')
        fills.append((row[0], Decimal(row[1])))
    return _validated_fill_quantities(fills, filled)


def _bind_fill_evidence(
    recorded: dict[str, ObservedFill], broker_order_id: str,
    quantities: Mapping[str, Decimal | None],
) -> None:
    for fill_id, quantity in quantities.items():
        previous = recorded.setdefault(fill_id, ObservedFill(broker_order_id, quantity))
        if previous.broker_order_id != broker_order_id:
            raise IntentIntegrityError('Recorded fill ID belongs to a different broker order')
        if previous.quantity is None and quantity is not None:
            raise IntentIntegrityError('Legacy fill quantity is unverified for this broker order')
        if previous.quantity != quantity:
            raise IntentIntegrityError('Recorded fill quantity changed')


def _unique_evidence_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise IntentIntegrityError('Duplicate field in broker observation evidence')
    return fields


# One contract controls live observations and audit-history reconstruction.
STATUS_MAP = {
    'new': 'BROKER_OPEN', 'accepted': 'BROKER_OPEN', 'pending_new': 'BROKER_OPEN',
    'accepted_for_bidding': 'BROKER_OPEN', 'held': 'BROKER_OPEN',
    'partially_filled': 'PARTIALLY_FILLED',
    'pending_cancel': 'PENDING_CANCEL', 'pending_replace': 'PENDING_REPLACE',
    'done_for_day': 'DONE_FOR_DAY', 'stopped': 'STOPPED',
    'suspended': 'SUSPENDED', 'calculated': 'CALCULATED',
    'filled': 'FILLED', 'canceled': 'BROKER_CANCELED',
    'expired': 'BROKER_EXPIRED', 'rejected': 'BROKER_REJECTED',
    'replaced': 'REPLACED_REVIEW_REQUIRED',
}
FINAL_STATES = {'FILLED', 'BROKER_CANCELED', 'BROKER_EXPIRED',
                'BROKER_REJECTED', 'REPLACED_REVIEW_REQUIRED'}


def _validated_observation(*, prior_status, prior_order_id, prior_filled,
                           quantity, broker_id, broker_status, filled,
                           replacement_id=None):
    if not isinstance(broker_id, str) or not broker_id or broker_status not in STATUS_MAP:
        raise IntentIntegrityError('Invalid broker order identity or status')
    if not isinstance(filled, Decimal) or not filled.is_finite() or filled < prior_filled or filled > quantity:
        raise IntentIntegrityError('Broker filled quantity invalid or regressed')
    if prior_order_id and broker_id != prior_order_id:
        raise IntentIntegrityError('Broker order ID changed')
    if prior_status == 'WITHDRAWN':
        raise IntentIntegrityError('Withdrawn intent cannot adopt broker order')
    if broker_status in {'new', 'accepted', 'pending_new', 'accepted_for_bidding', 'held', 'rejected'} and filled:
        raise IntentIntegrityError('Status contradicts filled quantity')
    if broker_status == 'partially_filled' and not (Decimal('0') < filled < quantity):
        raise IntentIntegrityError('Partial-fill status contradicts filled quantity')
    if broker_status == 'filled' and filled != quantity:
        raise IntentIntegrityError('Filled status contradicts quantity')
    if broker_status == 'replaced':
        if not isinstance(replacement_id, str) or not replacement_id or replacement_id == broker_id:
            raise IntentIntegrityError('Replacement must identify a distinct successor order')
    elif replacement_id is not None:
        raise IntentIntegrityError('Unexpected replacement identity')
    mapped = STATUS_MAP[broker_status]
    if prior_status in FINAL_STATES and (prior_status != mapped or prior_filled != filled):
        raise IntentIntegrityError('Final broker observation changed')
    if prior_status == 'REPLACED_REVIEW_REQUIRED':
        # A replacement requires separately verified successor ownership and fills.
        # No downstream dispatch may use this unresolved intent as available capacity.
        if mapped != prior_status:
            raise IntentIntegrityError('Replacement successor not qualified')
    return mapped


def _validate_request(req, journal_id):
    if not isinstance(req, OrderRequest):
        raise TypeError('OrderRequest required')
    if not re.fullmatch(r'ax' + re.escape(journal_id) + r'-[0-9a-f]{16}', req.client_order_id):
        raise IntentIntegrityError('Client order ID does not belong to this journal')
    try:
        stock_symbol(req.symbol)
    except (TypeError, ValueError) as exc:
        raise IntentIntegrityError('Invalid stock symbol') from exc
    if req.quantity.as_tuple().exponent < -9 or req.quantity < Decimal('0.000000001'):
        raise IntentIntegrityError('Unsupported quantity precision or minimum')
    # The current broker model only expresses market orders: never infer limit params.
    if req.order_type != 'market' or req.time_in_force != 'day':
        raise IntentIntegrityError('Unsupported order type or duration for equity intents')


REVIEW_FINDINGS = frozenset({
    'BROKER_EVIDENCE_INCOMPLETE',
    'REPLACEMENT_REQUIRES_RECONCILIATION',
    'MANUAL_INVESTIGATION_OPEN',
})
REVIEWABLE_STATUSES = frozenset({
    'OUTCOME_UNKNOWN', 'DISPATCH_PENDING', 'REPLACED_REVIEW_REQUIRED',
})


def _validate_review(*, intent_id, status, operator, reference, finding):
    if not isinstance(intent_id, str) or not intent_id or status not in REVIEWABLE_STATUSES:
        raise IntentIntegrityError('Operator review requires an uncertain intent')
    if finding not in REVIEW_FINDINGS:
        raise IntentIntegrityError('Unsupported operator finding')
    for value in (operator, reference):
        if not isinstance(value, str) or not 1 <= len(value) <= 256 or not value.strip():
            raise IntentIntegrityError('Nonempty bounded operator evidence required')


class IntentJournal:
    """Exclusive-owned SQLite intent journal; one venue/account binding per database.

    Durable commit precedes acknowledgement to callers. External order dispatch
    is deliberately outside the API: enabling POST requires an independently
    reviewed gateway and a different permission boundary in Rev.5.2.
    """

    def __init__(self, path: str | Path, *, venue: str, account_id: str):
        if not isinstance(venue, str) or not venue or not isinstance(account_id, str) or not account_id:
            raise ValueError('Nonempty venue and account identity required')
        source_path = Path(path)
        # Symlinks resolve to one lock name. Hard-linked SQLite aliases are unsafe
        # because SQLite WAL/shm sidecars are derived from the pathname.
        self.path = source_path.resolve(strict=False)
        if self.path.exists() and self.path.stat().st_nlink != 1:
            raise IntentIntegrityError('Hard-linked SQLite databases are unsupported')
        if self.path.exists() and self.path.is_dir():
            raise ValueError('Journal path is a directory')
        self._lock_file = None
        self._db = None
        self.venue = venue
        self.account_id = account_id
        try:
            self._lock_file = open(str(self.path) + '.lock', 'a+b')
            try:
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise IntentBusy('Intent journal already in use') from exc
            self._db = sqlite3.connect(str(self.path), isolation_level=None, timeout=0)
            if self.path.stat().st_nlink != 1:
                raise IntentIntegrityError('Unsafe hard-linked SQLite database')
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.execute('PRAGMA busy_timeout=0')
            self._db.execute('PRAGMA journal_mode=WAL')
            if self._db.execute('PRAGMA locking_mode=EXCLUSIVE').fetchone()[0].lower() != 'exclusive':
                raise IntentIntegrityError('Exclusive SQLite locking unavailable')
            self._db.execute('PRAGMA synchronous=FULL')
            self._initialize()
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None
        if self._lock_file is not None:
            try:
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_UN)
            finally:
                self._lock_file.close()
                self._lock_file = None

    def _initialize(self):
        db = self._db
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('''CREATE TABLE IF NOT EXISTS journal_meta (
                id INTEGER PRIMARY KEY CHECK(id=1), schema_version INTEGER NOT NULL,
                venue TEXT NOT NULL, account_id TEXT NOT NULL, journal_id TEXT NOT NULL,
                created_at TEXT NOT NULL, scan_checkpoint TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS intents (
                client_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, side TEXT NOT NULL,
                quantity TEXT NOT NULL, order_type TEXT NOT NULL, tif TEXT NOT NULL,
                status TEXT NOT NULL, broker_order_id TEXT UNIQUE,
                observed_filled_quantity TEXT NOT NULL, revision INTEGER NOT NULL,
                replaced_by_order_id TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS events (
                revision INTEGER PRIMARY KEY, client_id TEXT,
                action TEXT NOT NULL, detail TEXT NOT NULL,
                previous_hash TEXT NOT NULL, event_hash TEXT NOT NULL,
                FOREIGN KEY(client_id) REFERENCES intents(client_id))''')
            columns = {r[1] for r in db.execute('PRAGMA table_info(journal_meta)')}
            if 'journal_id' not in columns or 'created_at' not in columns or 'scan_checkpoint' not in columns:
                raise IntentIntegrityError('Legacy journal schema not compatible; preserve it as evidence')
            meta = db.execute('SELECT schema_version,venue,account_id,journal_id,created_at,scan_checkpoint FROM journal_meta WHERE id=1').fetchone()
            if meta is None:
                self.journal_id = secrets.token_hex(12)
                self.created_at = datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')
                db.execute('INSERT INTO journal_meta VALUES (1,7,?,?,?,?,NULL)', (self.venue, self.account_id, self.journal_id, self.created_at))
            else:
                if len(meta) != 6 or meta[:3] != (7, self.venue, self.account_id) or not re.fullmatch(r'[0-9a-f]{24}',meta[3]):
                    raise IntentIntegrityError('Journal schema or broker identity binding mismatch')
                self.journal_id = meta[3]
                self.created_at = meta[4]
                try:
                    parsed = datetime.fromisoformat(self.created_at.replace('Z', '+00:00'))
                    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0) or parsed > datetime.now(timezone.utc):
                        raise ValueError('Invalid creation time')
                except (ValueError, TypeError, AttributeError) as exc:
                    raise IntentIntegrityError('Journal creation timestamp invalid') from exc
            self.scan_checkpoint = meta[5] if meta else None
            self._verify_events()
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise

    def record_operator_review(self, client_id: str, *, operator: str,
                               evidence_reference: str, finding: str) -> int:
        """Durably record a human investigation WITHOUT resolving the order.

        This cannot clear OUTCOME_UNKNOWN or REPLACED_REVIEW_REQUIRED. External
        support evidence is referenced, not trusted as a fill or cancel receipt.
        """
        self._db.execute('BEGIN IMMEDIATE')
        try:
            prior = self._row(client_id)
            _validate_review(intent_id=client_id,
                             status=prior.status if prior else None,
                             operator=operator, reference=evidence_reference,
                             finding=finding)
            detail = json.dumps({'intent': client_id, 'operator': operator,
                                 'reference': evidence_reference, 'finding': finding},
                                sort_keys=True, separators=(',', ':'))
            rev = self._event(None, 'OPERATOR_REVIEW', detail)
            self._db.execute('COMMIT')
            return rev
        except BaseException:
            self._db.execute('ROLLBACK')
            raise

    def new_client_order_id(self):
        """Generate a collision-resistant, journal-scoped ID; no broker side effects."""
        return 'ax' + self.journal_id + '-' + secrets.token_hex(8)

    def _verify_events(self) -> ObservationEvidence:
        """Validate chained events, reconstruct intent rows, and recover fill evidence.

        This detects accidental corruption or uncoordinated database edits, but
        a SHA256 chain is not a digital signature or tamper-proof external log.
        """
        prior = 'GENESIS'
        count = 0
        materialized = {}
        fill_history = {}
        recorded_fills: dict[str, ObservedFill] = {}
        recorded_predecessors: dict[str, str] = {}
        has_quantity_observations = False
        last_checkpoint = None
        for rev, client_id, action, detail, predecessor, value in self._db.execute(
            'SELECT revision,client_id,action,detail,previous_hash,event_hash FROM events ORDER BY revision'
        ):
            count += 1
            if rev != count or predecessor != prior or value != _digest(prior, rev, client_id, action, detail):
                raise IntentIntegrityError('Journal audit chain corruption')
            if action == 'PREPARED':
                if client_id in materialized:
                    raise IntentIntegrityError('Repeated PREPARED event')
                try:
                    symbol,side,qty,order_type,tif = json.loads(detail)
                    if not all(isinstance(x,str) for x in (symbol,side,qty,order_type,tif)):
                        raise ValueError('Invalid prepared data')
                    request = OrderRequest(client_id,symbol,side,Decimal(qty),order_type,tif)
                    _validate_request(request, self.journal_id)
                    canonical = _canonical_decimal(request.quantity)
                except (ValueError,TypeError,KeyError) as exc:
                    raise IntentIntegrityError('Invalid prepared intent evidence') from exc
                materialized[client_id] = [symbol,side,canonical,order_type,tif,'PREPARED',None,'0',rev,None]
                fill_history[client_id] = set()
            elif action == 'OPERATOR_REVIEW' and client_id is None:
                # Evidence is an audit annotation only. It must never change
                # an intent status, release obligations, or authorize dispatch.
                try:
                    parsed = json.loads(detail)
                    if not isinstance(parsed, dict) or set(parsed) != {'intent', 'operator', 'reference', 'finding'}:
                        raise ValueError('Invalid operator review fields')
                    state = materialized.get(parsed['intent'])
                    _validate_review(intent_id=parsed['intent'],
                                     status=state[5] if state is not None else None,
                                     operator=parsed['operator'],
                                     reference=parsed['reference'],
                                     finding=parsed['finding'])
                except (TypeError, ValueError, KeyError, IntentIntegrityError) as exc:
                    raise IntentIntegrityError('Invalid operator review evidence') from exc
            elif action == 'CONTINUITY_CHECKPOINT' and client_id is None:
                try:
                    parsed = json.loads(detail)
                    if set(parsed) != {'checkpoint', 'barrier'} or parsed['barrier'] != 'READ_ONLY_CONTINUITY_COMPLETE':
                        raise ValueError('Invalid journal checkpoint evidence')
                    check = _utc_checkpoint(parsed['checkpoint'])
                    if last_checkpoint and check < last_checkpoint:
                        raise ValueError('Checkpoint regressed')
                    last_checkpoint = check
                except (TypeError, ValueError, KeyError) as exc:
                    raise IntentIntegrityError('Invalid journal checkpoint event') from exc
            else:
                if client_id not in materialized or client_id is None:
                    raise IntentIntegrityError('Event has no prepared intent')
                row = materialized[client_id]
                if action == 'WITHDRAWN':
                    if row[5] != 'PREPARED' or detail != 'LOCAL_ONLY_NO_BROKER_CANCELLATION':
                        raise IntentIntegrityError('Invalid withdrawal transition')
                    row[5]='WITHDRAWN'
                elif action == 'DISPATCH_PENDING':
                    if row[5] != 'PREPARED':
                        raise IntentIntegrityError('Invalid pre-dispatch marker')
                    try:
                        parsed = json.loads(detail)
                        if set(parsed) != {'barrier', 'checkpoint'} or parsed['barrier'] != 'NO_BROKER_WRITE_PERFORMED':
                            raise ValueError('Invalid checkpoint evidence')
                        check = _utc_checkpoint(parsed['checkpoint'])
                        if last_checkpoint and check < last_checkpoint:
                            raise ValueError('Checkpoint regressed')
                        last_checkpoint = check
                    except (TypeError, ValueError, KeyError) as exc:
                        raise IntentIntegrityError('Invalid dispatch checkpoint event') from exc
                    row[5]='DISPATCH_PENDING' 
                elif action == 'OUTCOME_UNKNOWN':
                    if row[5] not in ('PREPARED','DISPATCH_PENDING') or not detail:
                        raise IntentIntegrityError('Invalid uncertain outcome transition')
                    row[5]='OUTCOME_UNKNOWN'
                elif action == 'OBSERVED':
                    try:
                        evidence = json.loads(detail, object_pairs_hook=_unique_evidence_fields)
                        if not isinstance(evidence, dict):
                            raise ValueError('Unexpected evidence fields')
                        has_quantities = 'fills' in evidence
                        fill_field = 'fills' if has_quantities else 'fill_ids'
                        fields = {'order_id', 'status', 'filled_quantity', fill_field,
                                  'replaced_by_order_id'}
                        if has_quantities and 'replaces_order_id' in evidence:
                            fields.add('replaces_order_id')
                            if evidence['replaces_order_id'] is None:
                                raise ValueError('Missing observed replacement predecessor')
                        if set(evidence) != fields:
                            raise ValueError('Unexpected evidence fields')
                        if has_quantities:
                            has_quantity_observations = True
                        elif has_quantity_observations:
                            raise IntentIntegrityError('Legacy observation follows per-fill quantity evidence')
                        broker_id=evidence['order_id']
                        broker_status=evidence['status']
                        if not isinstance(evidence['filled_quantity'], str):
                            raise ValueError('Observed filled quantity must be a Decimal string')
                        filled_quantity = Decimal(evidence['filled_quantity'])
                        replacement_id=evidence['replaced_by_order_id']
                        mapped=_validated_observation(
                            prior_status=row[5], prior_order_id=row[6],
                            prior_filled=Decimal(row[7]), quantity=Decimal(row[2]),
                            broker_id=broker_id, broker_status=broker_status,
                            filled=filled_quantity, replacement_id=replacement_id)
                        # Earlier events have no reverse-link evidence. Only a
                        # positive observation can establish a durable binding.
                        _bind_replacement_predecessor(recorded_predecessors, broker_id,
                                                      evidence.get('replaces_order_id'), replacement_id)
                        filled = _canonical_decimal(filled_quantity)
                        quantities = _read_observed_fills(evidence, filled_quantity)
                        fill_ids = set(quantities)
                        if not fill_history[client_id].issubset(fill_ids):
                            raise ValueError('Previously recorded fill disappeared')
                        _bind_fill_evidence(recorded_fills, broker_id, quantities)
                        fill_history[client_id] = fill_ids
                        if row[5]=='REPLACED_REVIEW_REQUIRED' and row[9] != replacement_id:
                            raise ValueError('Replacement link changed')
                    except (TypeError, ValueError, KeyError, DecimalException) as exc:
                        raise IntentIntegrityError('Invalid broker observation evidence') from exc
                    row[5],row[6],row[7],row[9]=mapped,broker_id,filled,replacement_id
                else:
                    raise IntentIntegrityError('Unknown journal event action')
                row[8]=rev
            prior=value
        stored_checkpoint = self._db.execute('SELECT scan_checkpoint FROM journal_meta WHERE id=1').fetchone()[0]
        if (_utc_checkpoint(stored_checkpoint) if stored_checkpoint is not None else None) != last_checkpoint:
            raise IntentIntegrityError('Discovery checkpoint differs from event history')
        rows=self._db.execute('SELECT client_id,symbol,side,quantity,order_type,tif,status,broker_order_id,observed_filled_quantity,revision,replaced_by_order_id FROM intents').fetchall()
        if len(rows)!=len(materialized):
            raise IntentIntegrityError('Journal event/intent count mismatch')
        for client_id,symbol,side,qty,order_type,tif,status,broker_id,filled,rev,replacement_id in rows:
            expected=materialized.get(client_id)
            if expected is None or [symbol,side,qty,order_type,tif,status,broker_id,filled,rev,replacement_id]!=expected:
                raise IntentIntegrityError('Journal materialized state differs from event history')
        return ObservationEvidence(recorded_fills, recorded_predecessors)

    def _event(self, client_id: str | None, action: str, detail: str) -> int:
        row = self._db.execute('SELECT revision,event_hash FROM events ORDER BY revision DESC LIMIT 1').fetchone()
        revision, prior = (row[0]+1, row[1]) if row else (1, 'GENESIS')
        fingerprint = _digest(prior, revision, client_id, action, detail)
        self._db.execute('INSERT INTO events VALUES (?,?,?,?,?,?)', (revision, client_id, action, detail, prior, fingerprint))
        if client_id is not None:
            self._db.execute('UPDATE intents SET revision=? WHERE client_id=?', (revision, client_id))
        return revision

    def _row(self, client_id: str) -> IntentRecord | None:
        r = self._db.execute('SELECT client_id,symbol,side,quantity,order_type,tif,status,broker_order_id,observed_filled_quantity,revision,replaced_by_order_id FROM intents WHERE client_id=?', (client_id,)).fetchone()
        return IntentRecord(r[0],r[1],r[2],Decimal(r[3]),r[4],r[5],r[6],r[7],Decimal(r[8]),r[9],r[10]) if r else None

    def get(self, client_id: str) -> IntentRecord | None:
        if not isinstance(client_id, str) or not client_id:
            raise ValueError('Nonempty client_order_id required')
        return self._row(client_id)

    def events(self, client_id: str) -> tuple[tuple[int,str,str],...]:
        if self._row(client_id) is None:
            raise IntentIntegrityError('Unknown order intent')
        return tuple(self._db.execute('SELECT revision,action,detail FROM events WHERE client_id=? ORDER BY revision', (client_id,)))

    def observed_fill_owners(self) -> dict[str, str]:
        """Return the verified OBSERVED history's fill IDs and their broker order IDs."""
        return {fill_id: fill.broker_order_id for fill_id, fill in self.observed_fills().items()}

    def observed_fills(self) -> dict[str, ObservedFill]:
        """Return verified fill ownership and quantities, with None for legacy quantities."""
        return self.observation_evidence().fills

    def observation_evidence(self) -> ObservationEvidence:
        """Return verified fill and replacement predecessor bindings."""
        return self._verify_events()

    def journal_events(self) -> tuple[tuple[int, str, str], ...]:
        """Global operational events; never attributed to a trading intent."""
        return tuple(self._db.execute(
            'SELECT revision,action,detail FROM events WHERE client_id IS NULL ORDER BY revision'))

    def prepare(self, request: OrderRequest) -> IntentRecord:
        if not isinstance(request, OrderRequest):
            raise TypeError('OrderRequest required')
        _validate_request(request, self.journal_id)
        spec = (request.symbol, request.side, _canonical_decimal(request.quantity), request.order_type, request.time_in_force)
        self._db.execute('BEGIN IMMEDIATE')
        try:
            old = self._row(request.client_order_id)
            if old:
                old_spec = (old.symbol,old.side,_canonical_decimal(old.quantity),old.order_type,old.time_in_force)
                if old_spec != spec:
                    raise IntentIntegrityError('Client order ID reused for different intent')
                result = old
            else:
                self._db.execute('INSERT INTO intents VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                                 (request.client_order_id,*spec,'PREPARED',None,'0',0,None))
                self._event(request.client_order_id, 'PREPARED',json.dumps(spec, separators=(',', ':')))
                result = self._row(request.client_order_id)
            self._db.execute('COMMIT')
            return result
        except BaseException:
            self._db.execute('ROLLBACK')
            raise

    def withdraw(self, client_id: str, broker: BrokerPort) -> IntentRecord:
        """Locally withdraw only after a fresh broker lookup; no broker cancellation.

        This check is not evidence of non-submission and cannot replace the
        independent continuity barrier before any future dispatch.
        """
        self._db.execute('BEGIN IMMEDIATE')
        try:
            old = self._row(client_id)
            if old is None or old.status not in ('PREPARED', 'WITHDRAWN'):
                raise IntentIntegrityError('Only local PREPARED intents can be withdrawn')
            if broker.venue != self.venue:
                raise IntentIntegrityError('Broker venue mismatch')
            account = broker.get_account()
            if account.account_id != self.account_id or account.status != 'ACTIVE':
                raise IntentIntegrityError('Broker account mismatch or inactive')
            if broker.get_order_by_client_order_id(client_id) is not None:
                raise IntentIntegrityError('Broker order prevents local withdrawal')
            if old.status == 'PREPARED':
                self._db.execute("UPDATE intents SET status='WITHDRAWN' WHERE client_id=?", (client_id,))
                self._event(client_id, 'WITHDRAWN', 'LOCAL_ONLY_NO_BROKER_CANCELLATION')
            result = self._row(client_id)
            self._db.execute('COMMIT')
            return result
        except BaseException:
            self._db.execute('ROLLBACK')
            raise

    def mark_dispatch_pending(self, client_id: str, broker: BrokerPort) -> IntentRecord:
        """Persist pre-dispatch uncertainty; does NOT authorize or send an order.

        Once marked, local withdrawal is forbidden. Even if order lookups report
        not found, another submission is forbidden. External dispatch requires
        separately reviewed exposure and permission gates (not in Rev.5.2.1).
        """
        from order_control.recovery import assess_broker_continuity
        # The same exclusive database transaction spans the fresh continuity
        # assessment and the durable transition. There is no broker POST.
        self._db.execute('BEGIN IMMEDIATE')
        try:
            old = self._row(client_id)
            if old is None or old.status != 'PREPARED':
                raise IntentIntegrityError('Only a prepared intent can enter dispatch pending')
            report = assess_broker_continuity(self, broker, verify_fill_history=True)
            if client_id in report.known_owned_order_ids:
                raise IntentIntegrityError('Existing broker order prevents a new dispatch marker')
            if report.unresolved_intents != (client_id,):
                # No reservation engine exists yet. Do not transition one
                # intent when any other unresolved intent is present.
                raise IntentIntegrityError('Other unresolved intents prevent dispatch marker')
            self._db.execute("UPDATE intents SET status='DISPATCH_PENDING' WHERE client_id=?", (client_id,))
            if report.checkpoint is None or not report.fill_history_checked:
                raise IntentIntegrityError('Continuity report lacks broker-time checkpoint')
            self.scan_checkpoint = _checkpoint_text(_utc_checkpoint(report.checkpoint))
            self._db.execute('UPDATE journal_meta SET scan_checkpoint=? WHERE id=1', (self.scan_checkpoint,))
            self._event(client_id, 'DISPATCH_PENDING', json.dumps({
                'barrier': 'NO_BROKER_WRITE_PERFORMED', 'checkpoint': _checkpoint_text(_utc_checkpoint(report.checkpoint))},
                sort_keys=True, separators=(',', ':')))
            result = self._row(client_id)
            self._db.execute('COMMIT')
            return result
        except BaseException:
            self._db.execute('ROLLBACK')
            self.scan_checkpoint = self._db.execute('SELECT scan_checkpoint FROM journal_meta WHERE id=1').fetchone()[0]
            raise

    def catch_up_continuity(self, broker: BrokerPort, *, max_window_seconds: int = 600):
        """Validate one bounded broker-history interval without a dispatch transition.

        Successful chunks advance a durable, hash-linked checkpoint. The caller
        can repeat the operation until caught up. No broker writes occur.
        """
        from order_control.recovery import assess_broker_continuity
        if type(max_window_seconds) is not int or not 60 <= max_window_seconds <= 3600:
            raise ValueError('Catch-up window must be 60..3600 whole seconds')
        self._db.execute('BEGIN IMMEDIATE')
        try:
            baseline = (_utc_checkpoint(self.scan_checkpoint) if self.scan_checkpoint
                        else _utc_checkpoint(self.created_at) - timedelta(minutes=5))
            scan_end = baseline + timedelta(seconds=max_window_seconds)
            report = assess_broker_continuity(self, broker, scan_until=scan_end, verify_fill_history=True)
            if report.checkpoint is None or not report.fill_history_checked:
                raise IntentIntegrityError('No verified catch-up checkpoint')
            new_checkpoint = _utc_checkpoint(report.checkpoint)
            if new_checkpoint - baseline < timedelta(seconds=1):
                # Expected terminal condition: no new verified range to commit.
                self._db.execute('ROLLBACK')
                self.scan_checkpoint = self._db.execute(
                    'SELECT scan_checkpoint FROM journal_meta WHERE id=1').fetchone()[0]
                return replace(report, status='CAUGHT_UP',
                    checkpoint=self.scan_checkpoint)
            canonical = _checkpoint_text(new_checkpoint)
            self._db.execute('UPDATE journal_meta SET scan_checkpoint=? WHERE id=1', (canonical,))
            self._event(None, 'CONTINUITY_CHECKPOINT', json.dumps({
                'barrier': 'READ_ONLY_CONTINUITY_COMPLETE', 'checkpoint': canonical},
                sort_keys=True, separators=(',', ':')))
            self.scan_checkpoint = canonical
            self._db.execute('COMMIT')
            return report
        except BaseException:
            self._db.execute('ROLLBACK')
            self.scan_checkpoint = self._db.execute('SELECT scan_checkpoint FROM journal_meta WHERE id=1').fetchone()[0]
            raise

    def list_intents(self) -> tuple[IntentRecord, ...]:
        """Read complete local materialized intents while holding exclusive ownership."""
        return tuple(self._row(row[0]) for row in self._db.execute(
            'SELECT client_id FROM intents ORDER BY client_id'))

    def mark_external_outcome_unknown(self, client_id: str, *, evidence_reference: str) -> IntentRecord:
        """Operator records an externally observed ambiguous attempt, not a retry permit.

        This method cannot initiate any submission. Its evidence reference is a
        non-secret audit identifier, never a request payload or credentials.
        """
        if not isinstance(evidence_reference,str) or not 1 <= len(evidence_reference) <= 256:
            raise ValueError('Nonempty external evidence reference required (<=256 chars)')
        self._db.execute('BEGIN IMMEDIATE')
        try:
            old = self._row(client_id)
            if old is None or old.status not in ('PREPARED','DISPATCH_PENDING'):
                raise IntentIntegrityError('Cannot mark unknown without prepared/pending intent')
            self._db.execute("UPDATE intents SET status='OUTCOME_UNKNOWN' WHERE client_id=?", (client_id,))
            self._event(client_id, 'OUTCOME_UNKNOWN', evidence_reference)
            result = self._row(client_id)
            self._db.execute('COMMIT')
            return result
        except BaseException:
            self._db.execute('ROLLBACK')
            raise

    def reconcile_observed(self, broker: BrokerPort, client_id: str) -> IntentRecord:
        """Record verified order and complete reported fills; no broker writes.

        The broker's evidence must be complete at this instant. A missing or
        lagged activity leaves the current journal state unchanged.
        """
        old = self._row(client_id)
        if old is None or old.status == 'WITHDRAWN':
            raise IntentIntegrityError('No eligible local intent for observation')
        if broker.venue != self.venue:
            raise IntentIntegrityError('Broker venue mismatch')
        account = broker.get_account()
        if account.account_id != self.account_id or account.status != 'ACTIVE':
            raise IntentIntegrityError('Broker account mismatch or inactive')
        try:
            with localcontext() as quantity_math:
                quantity_math.traps[Inexact] = True
                order, fills = reconcile_order_fills(broker, client_id)
                quantities = _validated_fill_quantities(
                    ((fill.activity_id, fill.quantity) for fill in fills), order.filled_quantity,
                )
        except BrokerError as exc:
            raise IntentIntegrityError('Broker outcome or fill evidence not conclusively verified') from exc
        except DecimalException as exc:
            raise IntentIntegrityError('Observed fill quantities cannot be reconciled exactly') from exc
        if (order.symbol != old.symbol or order.side != old.side or order.quantity != old.quantity
                or order.order_type != old.order_type or order.time_in_force != old.time_in_force):
            raise IntentIntegrityError('Broker order terms differ from durable intent')
        if old.broker_order_id and old.broker_order_id != order.order_id:
            raise IntentIntegrityError('Broker order ID changed')
        if order.filled_quantity < old.observed_filled_quantity:
            raise IntentIntegrityError('Broker reported filled quantity regressed')
        status = _validated_observation(
            prior_status=old.status, prior_order_id=old.broker_order_id,
            prior_filled=old.observed_filled_quantity, quantity=old.quantity,
            broker_id=order.order_id, broker_status=order.status,
            filled=order.filled_quantity,
            replacement_id=order.replaced_by_order_id)
        if old.status == 'REPLACED_REVIEW_REQUIRED' and old.replaced_by_order_id != order.replaced_by_order_id:
            raise IntentIntegrityError('Replacement identity changed')
        filled_quantity = _canonical_decimal(order.filled_quantity)
        observation = {'order_id': order.order_id, 'status': order.status, 'filled_quantity': filled_quantity,
                       'fills': [(fill_id, _canonical_decimal(qty)) for fill_id, qty in sorted(quantities.items())],
                       'replaced_by_order_id': order.replaced_by_order_id}
        if order.replaces_order_id is not None:
            observation['replaces_order_id'] = order.replaces_order_id
        detail = json.dumps(observation, sort_keys=True, separators=(',', ':'))
        self._db.execute('BEGIN IMMEDIATE')
        try:
            fresh = self._row(client_id)
            if fresh != old:
                raise IntentIntegrityError('Intent changed during broker observation')
            evidence = self._verify_events()
            _bind_replacement_predecessor(evidence.replacement_predecessors, order.order_id,
                                          order.replaces_order_id, order.replaced_by_order_id)
            recorded_fills = evidence.fills
            if any(fill.broker_order_id == order.order_id and fill_id not in quantities
                   for fill_id, fill in recorded_fills.items()):
                raise IntentIntegrityError('Previously observed fill IDs disappeared')
            _bind_fill_evidence(recorded_fills, order.order_id, quantities)
            last = self._db.execute("SELECT detail FROM events WHERE client_id=? AND action='OBSERVED' ORDER BY revision DESC LIMIT 1", (client_id,)).fetchone()
            if last and last[0] == detail and old.status == status:
                result = old
            else:
                self._db.execute('UPDATE intents SET status=?,broker_order_id=?,observed_filled_quantity=?,replaced_by_order_id=? WHERE client_id=?',
                                 (status,order.order_id,filled_quantity,order.replaced_by_order_id,client_id))
                self._event(client_id, 'OBSERVED', detail)
                result = self._row(client_id)
            self._db.execute('COMMIT')
            return result
        except BaseException:
            self._db.execute('ROLLBACK')
            raise
