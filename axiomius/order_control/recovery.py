"""Rev.5.2.1 read-only, fail-closed broker/journal continuity assessment.

This is NOT an authorization layer. No order may be submitted based on this
report. Broker order-history retention, lag, and non-atomicity require later
broker-backed qualification and reconciled risk reservations.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Context, Decimal, DecimalException, Inexact, InvalidOperation, Overflow
from datetime import datetime, timezone, timedelta

from broker.integrity import order_id_key, validate_activity, validate_order_lookup
from broker.market_data import broker_time
from broker.port import Activity, BrokerError, BrokerPort, Order
from order_control.journal import (STATUS_MAP, IntentIntegrityError, IntentJournal, IntentRecord,
                                   ObservationEvidence, _validated_observation)


_TERMINAL_INTENTS = frozenset({'FILLED', 'BROKER_CANCELED', 'BROKER_EXPIRED', 'BROKER_REJECTED'})
# Two 40-request order scans, up to 100 direct reads, two 8-request fill
# scans, and account/clock reads fit within the existing 200-request budget
# for one assessment. This is a local bound, independent of venue throttling.
_CHECKPOINT_FILL_PAGES = 8


@dataclass(frozen=True)
class ContinuityReport:
    journal_id: str
    broker_orders_seen: int
    journal_orders_seen: int
    unresolved_intents: tuple[str, ...]
    known_owned_order_ids: tuple[str, ...]
    dispatch_authorized: bool = False
    checkpoint: str | None = None
    status: str = 'ADVANCED'
    fill_history_checked: bool = False


def _index_orders(items: tuple[Order, ...]) -> dict[str, Order]:
    indexed: dict[str, Order] = {}
    ids: set[str] = set()
    for order in items:
        if (not isinstance(order, Order)
                or not all(isinstance(value, str) and value and value == value.strip()
                           for value in (order.order_id, order.client_order_id))):
            raise IntentIntegrityError('Malformed broker order in continuity scan')
        key = order_id_key(order.order_id)
        if key in ids or order.client_order_id in indexed:
            raise IntentIntegrityError('Duplicate broker order identity in continuity scan')
        ids.add(key)
        indexed[order.client_order_id] = order
    return indexed


def _stable_identity(order: Order) -> tuple:
    return (order_id_key(order.order_id), order.client_order_id, order.symbol, order.side,
            order.quantity, order.order_type, order.time_in_force)


def _link_key(link: str | None) -> str | None:
    if link is None:
        return None
    if not isinstance(link, str) or not link or link != link.strip():
        raise IntentIntegrityError('Invalid replacement link in continuity evidence')
    return order_id_key(link)


def _require_predecessor(order: Order, expected: str | None) -> None:
    predecessor = _link_key(order.replaces_order_id)
    if predecessor is not None and predecessor in (order_id_key(order.order_id),
                                                    _link_key(order.replaced_by_order_id)):
        raise IntentIntegrityError('Invalid replacement predecessor in continuity evidence')
    if expected is not None and predecessor != expected:
        raise IntentIntegrityError('Replacement predecessor changed or disappeared')


def _require_progress(earlier: Order, later: Order) -> None:
    """Validate successive observations of the same owned order."""
    successor = _link_key(earlier.replaced_by_order_id)
    if successor is not None and successor != _link_key(later.replaced_by_order_id):
        raise IntentIntegrityError('Replacement successor changed between broker observations')
    _require_predecessor(later, _link_key(earlier.replaces_order_id))
    _validated_observation(prior_status=STATUS_MAP[earlier.status],
                           prior_order_id=order_id_key(earlier.order_id),
                           prior_filled=earlier.filled_quantity, quantity=earlier.quantity,
                           broker_id=order_id_key(later.order_id), broker_status=later.status,
                           filled=later.filled_quantity, replacement_id=_link_key(later.replaced_by_order_id))


def _activity_scan(broker: BrokerPort) -> dict[str, Activity]:
    fills: dict[str, Activity] = {}
    try:
        for fill in broker.get_activities(max_pages=_CHECKPOINT_FILL_PAGES):
            validate_activity(fill)
            if fill.activity_id in fills:
                raise IntentIntegrityError('Duplicate activity in checkpoint fill evidence')
            if len(fills) >= (_CHECKPOINT_FILL_PAGES - 1) * 100:
                raise IntentIntegrityError('Checkpoint fill evidence exceeds the activity budget')
            fills[fill.activity_id] = fill
    except (BrokerError, TypeError, AttributeError) as exc:
        raise IntentIntegrityError('Scoped checkpoint fill evidence unavailable') from exc
    return fills


def _verify_fill_continuity(broker: BrokerPort, local: dict[str, IntentRecord], prefix: str,
                            observed: dict[str, Order], evidence: ObservationEvidence,
                            read_by_id: Callable[[str], Order]) -> None:
    fills = _activity_scan(broker)
    for client_id, intent in local.items():
        order = observed.get(client_id)
        if order is None and intent.status in _TERMINAL_INTENTS and intent.broker_order_id is not None:
            # Scoped history can omit an older completed order. Its absence
            # cannot substitute for a current identity and terminal observation.
            order = read_by_id(intent.broker_order_id)
            if (order.client_order_id != client_id or order.symbol != intent.symbol
                    or order.side != intent.side or order.quantity != intent.quantity
                    or order.order_type != intent.order_type or order.time_in_force != intent.time_in_force
                    or STATUS_MAP[order.status] != intent.status):
                raise IntentIntegrityError('Historical order contradicts durable intent')
            _require_predecessor(order, evidence.replacement_predecessors.get(order_id_key(order.order_id)))
            observed[client_id] = order
        if order is not None and order.filled_quantity != intent.observed_filled_quantity:
            raise IntentIntegrityError('Observed fills must be durably reconciled before checkpointing')
        if (intent.replaced_by_order_id is not None
                or (order is not None and order.replaced_by_order_id is not None)):
            # A successor can already have filled with no activity visible at
            # this instant. Keep the chain pending independent reconciliation.
            raise IntentIntegrityError('Unresolved replacement chain prevents fill checkpointing')

    by_order_id: dict[str, Order] = {}
    for order in observed.values():
        key = order_id_key(order.order_id)
        if key in by_order_id:
            raise IntentIntegrityError('Conflicting broker order ownership during fill discovery')
        by_order_id[key] = order

    if evidence.fills.keys() - fills.keys():
        raise IntentIntegrityError('Recorded activity is missing from checkpoint fill evidence')
    # Even outside journal scope, attributed rows cannot account for more
    # shares than the order reports. Trap rounding instead of hiding excess.
    quantity_math = Context(prec=38, Emin=-38, Emax=37, clamp=0,
                            traps=[Inexact, InvalidOperation, Overflow])
    totals: dict[str, Decimal] = {}
    for activity_id, fill in fills.items():
        key = order_id_key(fill.order_id)
        prior = evidence.fills.get(activity_id)
        if prior is not None and (order_id_key(prior.broker_order_id) != key or prior.quantity != fill.quantity):
            raise IntentIntegrityError('Activity contradicts durable fill ownership or quantity')
        order = by_order_id.get(key)
        if order is None:
            order = read_by_id(fill.order_id)
            if order.client_order_id in observed:
                raise IntentIntegrityError('Conflicting client order identity during fill discovery')
            observed[order.client_order_id] = order
            by_order_id[key] = order
        if (fill.symbol != order.symbol or fill.side != order.side
                or not isinstance(order.filled_quantity, Decimal) or not order.filled_quantity.is_finite()):
            raise IntentIntegrityError('Fill contradicts observed order evidence')
        try:
            totals[key] = quantity_math.add(totals.get(key, Decimal(0)), fill.quantity)
        except DecimalException as exc:
            raise IntentIntegrityError('Checkpoint activity quantities cannot be added exactly') from exc
        if totals[key] > order.filled_quantity:
            raise IntentIntegrityError('Checkpoint activities exceed observed order quantity')
        if prior is None and (order.client_order_id.startswith(prefix)
                              or order.replaces_order_id is not None or order.replaced_by_order_id is not None):
            raise IntentIntegrityError('Unattributed owned or replacement fill prevents checkpointing')
        if prior is not None and not order.client_order_id.startswith(prefix):
            raise IntentIntegrityError('Recorded fill is no longer attributed to its journal')

    if _activity_scan(broker) != fills:
        raise IntentIntegrityError('Checkpoint fill evidence changed between reads')


def assess_broker_continuity(journal: IntentJournal, broker: BrokerPort, *,
                             scan_until: datetime | None = None,
                             verify_fill_history: bool = False) -> ContinuityReport:
    """Conservative scoped discovery and direct verification of observed orders.

    Neither API history nor a successful not-found lookup establishes a
    historical negative; this report cannot grant dispatch authorization.
    Checkpoint writers require corroborated book and activity observations.
    """
    if broker.venue != journal.venue:
        raise IntentIntegrityError('Broker venue mismatch')
    try:
        account = broker.get_account()
        if (account.account_id != journal.account_id or account.status != 'ACTIVE'
                or account.currency != 'USD' or not account.cash.is_finite()
                or not account.buying_power.is_finite()):
            raise IntentIntegrityError('Broker account not qualified for continuity assessment')
        # Broker time is authoritative for the upper boundary. A host clock
        # offset beyond policy prevents use of locally initialized creation times.
        scan_started = datetime.now(timezone.utc)
        broker_clock = broker.get_clock()
        broker_now = broker_time(broker_clock.timestamp)
        if abs((broker_now - scan_started).total_seconds()) > 2:
            raise IntentIntegrityError('Broker/host clock disagreement; continuity unqualified')
        created = datetime.fromisoformat(journal.created_at.replace('Z', '+00:00'))
        previous = (datetime.fromisoformat(journal.scan_checkpoint.replace('Z','+00:00'))
                    if journal.scan_checkpoint else created - timedelta(minutes=5))
        # Five-minute overlap and 30-second visibility delay are *policy*;
        # neither asserts an Alpaca visibility bound or infinite retention.
        left = previous - timedelta(minutes=5)
        if scan_until is not None:
            if (not isinstance(scan_until, datetime) or scan_until.tzinfo is None
                    or scan_until.utcoffset() is None):
                raise IntentIntegrityError('Invalid catch-up scan boundary')
            # Never advance beyond broker-time at assessment start minus the
            # visibility margin; cannot certify late-arriving orders.
            right = min(scan_until.astimezone(timezone.utc), broker_now - timedelta(seconds=30))
            if right <= left + timedelta(seconds=30):
                raise IntentIntegrityError('Catch-up interval cannot advance safely')
        else:
            right = broker_now + timedelta(days=1)
        format_time = lambda t: t.isoformat(timespec='microseconds').replace('+00:00','Z')
        first = _index_orders(broker.get_order_history_window(format_time(left), format_time(right)))
        second = _index_orders(broker.get_order_history_window(format_time(left), format_time(right)))
    except (BrokerError, ValueError, TypeError, AttributeError) as exc:
        raise IntentIntegrityError('Scoped broker continuity evidence unavailable') from exc
    if first.keys() != second.keys():
        raise IntentIntegrityError('Broker order identity set changed during continuity assessment')
    local = {intent.client_order_id: intent for intent in journal.list_intents()}
    prefix = 'ax' + journal.journal_id + '-'
    evidence = (journal.observation_evidence()
                if verify_fill_history or any(intent.broker_order_id is not None for intent in local.values())
                else ObservationEvidence({}, {}))
    predecessors = evidence.replacement_predecessors
    for client_id, older in first.items():
        newer = second[client_id]
        if _stable_identity(older) != _stable_identity(newer):
            raise IntentIntegrityError('Immutable broker order terms changed during continuity assessment')
        if not client_id.startswith(prefix):
            continue  # account's unrelated orders may fill or change status
        intent = local.get(client_id)
        if intent is None:
            raise IntentIntegrityError('Orphan broker order under this journal identity')
        if intent.status in ('PREPARED', 'WITHDRAWN'):
            raise IntentIntegrityError('Broker order contradicts local undispatched intent')
        if (newer.symbol != intent.symbol or newer.side != intent.side
                or newer.quantity != intent.quantity
                or newer.order_type != intent.order_type
                or newer.time_in_force != intent.time_in_force):
            raise IntentIntegrityError('Owned broker order differs from local intent terms')
        if intent.broker_order_id and order_id_key(intent.broker_order_id) != order_id_key(newer.order_id):
            raise IntentIntegrityError('Broker order identity differs from journal observation')
        if (not isinstance(older.status, str) or older.status not in STATUS_MAP
                or not isinstance(newer.status, str) or newer.status not in STATUS_MAP
                or not isinstance(older.filled_quantity, Decimal)
                or not isinstance(newer.filled_quantity, Decimal)
                or not older.filled_quantity.is_finite() or not newer.filled_quantity.is_finite()
                or not Decimal(0) <= older.filled_quantity <= newer.filled_quantity <= intent.quantity):
            raise IntentIntegrityError('Owned broker order fill/status evidence invalid')
        # The first read must also respect durable evidence. A later matching
        # response cannot erase an earlier contradiction.
        _validated_observation(prior_status=intent.status, prior_order_id=_link_key(intent.broker_order_id),
                               prior_filled=intent.observed_filled_quantity, quantity=intent.quantity,
                               broker_id=order_id_key(older.order_id), broker_status=older.status,
                               filled=older.filled_quantity, replacement_id=_link_key(older.replaced_by_order_id))
        if (intent.replaced_by_order_id is not None
                and _link_key(intent.replaced_by_order_id) != _link_key(older.replaced_by_order_id)):
            raise IntentIntegrityError('Replacement successor contradicts durable observation')
        _require_predecessor(older, predecessors.get(order_id_key(older.order_id)))
        _require_progress(older, newer)

    # Preserve the recent-terminal guard in order-only diagnostics.
    # Checkpoint assessments directly retrace terminal orders missing from history.
    anchor = journal._db.execute(
        "SELECT revision FROM events WHERE action IN ('DISPATCH_PENDING','CONTINUITY_CHECKPOINT') ORDER BY revision DESC LIMIT 1"
    ).fetchone()
    anchor_revision = anchor[0] if anchor and journal.scan_checkpoint is not None else 0
    for client_id, intent in local.items():
        if (intent.broker_order_id and intent.status in
                _TERMINAL_INTENTS and intent.revision > anchor_revision and client_id not in second
                and scan_until is None and not verify_fill_history):
            raise IntentIntegrityError('Recently finalized broker order missing from discovery')

    # An uncertain submission has no broker ID yet. Its discovery window may
    # have fallen behind the checkpoint, so look it up by client ID on EVERY
    # assessment (including catch-up), regardless of whether it was in the
    # bounded history response. A not-found result NEVER resolves uncertainty.
    rechecks = 0
    directly_found: set[str] = set()
    observed_orders = dict(second)

    def count_direct_read() -> None:
        nonlocal rechecks
        rechecks += 1
        if rechecks > 100:
            raise IntentIntegrityError('Unresolved order lookup budget exceeded')

    def read_by_id(order_id: str) -> Order:
        count_direct_read()
        try:
            return validate_order_lookup(broker.get_order_by_id(order_id), order_id)
        except (BrokerError, ValueError, AttributeError) as exc:
            raise IntentIntegrityError('Broker-ID lookup evidence unavailable') from exc

    for client_id, intent in local.items():
        needs_lookup = (intent.status in {'DISPATCH_PENDING', 'OUTCOME_UNKNOWN'}
                        or (intent.broker_order_id is not None
                            and intent.status not in _TERMINAL_INTENTS))
        if not needs_lookup:
            continue
        count_direct_read()
        try:
            observed = broker.get_order_by_client_order_id(client_id)
        except BrokerError as exc:
            raise IntentIntegrityError('Unresolved order lookup unavailable') from exc
        if observed is None:
            if intent.broker_order_id is not None or (verify_fill_history and client_id in second):
                raise IntentIntegrityError('Previously observed broker order disappeared')
            # Dispatch may have happened but Alpaca has not surfaced it yet.
            continue
        if (not isinstance(observed, Order) or observed.client_order_id != client_id
                or not isinstance(observed.order_id, str) or not observed.order_id
                or not isinstance(observed.status, str) or observed.symbol != intent.symbol
                or not isinstance(observed.quantity, Decimal) or not observed.quantity.is_finite()
                or observed.side != intent.side or observed.quantity != intent.quantity
                or observed.order_type != intent.order_type
                or observed.time_in_force != intent.time_in_force
                or (intent.broker_order_id is not None
                    and order_id_key(observed.order_id) != order_id_key(intent.broker_order_id))
                or not isinstance(observed.filled_quantity, Decimal)
                or not observed.filled_quantity.is_finite()
                or observed.filled_quantity < intent.observed_filled_quantity):
            raise IntentIntegrityError('Unresolved broker order identity or fills inconsistent')
        _validated_observation(prior_status=intent.status,
                               prior_order_id=_link_key(intent.broker_order_id),
                               prior_filled=intent.observed_filled_quantity,
                               quantity=intent.quantity, broker_id=order_id_key(observed.order_id),
                               broker_status=observed.status,
                               filled=observed.filled_quantity,
                               replacement_id=_link_key(observed.replaced_by_order_id))
        _require_predecessor(observed, predecessors.get(order_id_key(observed.order_id)))
        if (intent.replaced_by_order_id is not None
                and _link_key(intent.replaced_by_order_id) != _link_key(observed.replaced_by_order_id)):
            raise IntentIntegrityError('Replacement successor contradicts durable observation')
        history = second.get(client_id)
        if history is not None:
            if _stable_identity(observed) != _stable_identity(history):
                raise IntentIntegrityError('Direct broker lookup contradicts scoped history')
            _require_progress(history, observed)
        elif journal.scan_checkpoint is None:
            raise IntentIntegrityError('Unresolved broker order absent from initial scoped discovery')
        if intent.broker_order_id is not None:
            # Known unresolved orders need both endpoints, even outside the window.
            # Both reads draw from the existing direct-request budget.
            by_id = read_by_id(intent.broker_order_id)
            if _stable_identity(by_id) != _stable_identity(observed):
                raise IntentIntegrityError('Broker-ID lookup contradicts client-order lookup')
            _require_progress(observed, by_id)
            observed = by_id
        observed_orders[client_id] = observed
        directly_found.add(client_id)
    if verify_fill_history:
        _verify_fill_continuity(broker, local, prefix, observed_orders, evidence, read_by_id)
    unresolved = tuple(sorted(client_id for client_id, intent in local.items()
                              if intent.status not in ('WITHDRAWN', 'FILLED', 'BROKER_CANCELED',
                                                       'BROKER_EXPIRED', 'BROKER_REJECTED')))
    owned = tuple(sorted({client_id for client_id in second if client_id.startswith(prefix)} | directly_found))
    # Lag checkpoint behind scan-start broker time, not completion time.
    proposed = (right - timedelta(seconds=30) if scan_until is not None
                else broker_now - timedelta(seconds=30))
    old_checkpoint = (datetime.fromisoformat(journal.scan_checkpoint.replace('Z','+00:00'))
                      if journal.scan_checkpoint else None)
    if old_checkpoint and proposed < old_checkpoint:
        raise IntentIntegrityError('Broker time precedes discovery checkpoint')
    return ContinuityReport(journal.journal_id, len(second), len(local), unresolved, owned,
                            checkpoint=format_time(proposed), fill_history_checked=verify_fill_history)
