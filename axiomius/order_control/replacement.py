"""Rev.5.2.2.3 read-only replacement-chain evidence assessment.

An exhaustive broker-visible history is NOT proof of retention, atomicity, or
absence of a late order. This module never releases a reservation, modifies
journal states, or authorizes dispatch.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, DecimalException, Inexact, getcontext

from broker.integrity import order_id_key, validate_order_lookup
from broker.port import Activity, BrokerError, BrokerPort, Order
from order_control.journal import FINAL_STATES, STATUS_MAP, IntentIntegrityError, IntentJournal


@dataclass(frozen=True)
class ReplacementEvidence:
    predecessor_client_id: str
    order_ids: tuple[str, ...]
    client_ids: tuple[str, ...]
    filled_shares: Decimal
    verified_fill_ids: tuple[str, ...]
    successor_quantity: Decimal
    successor_remaining_shares: Decimal
    chain_terminal: bool
    release_authorized: bool = False
    dispatch_authorized: bool = False


def _link_key(link: str | None) -> str | None:
    if link is None:
        return None
    if not isinstance(link, str) or not link or link != link.strip():
        raise IntentIntegrityError('Invalid replacement history order link')
    return order_id_key(link)


def _identity(order: Order) -> tuple:
    return (order_id_key(order.order_id), order.client_order_id, order.symbol, order.side,
            order.quantity, order.order_type, order.time_in_force,
            _link_key(order.replaced_by_order_id), _link_key(order.replaces_order_id))


def _snapshot(broker: BrokerPort) -> dict[str, Order]:
    rows = broker.get_order_history_complete()
    by_id: dict[str, Order] = {}
    clients: set[str] = set()
    for o in rows:
        if (not isinstance(o, Order)
                or not all(isinstance(key, str) and key and key == key.strip()
                           for key in (o.order_id, o.client_order_id))):
            raise IntentIntegrityError('Replacement history has invalid identity')
        order_key = order_id_key(o.order_id)
        if order_key in by_id or o.client_order_id in clients:
            raise IntentIntegrityError('Replacement history has duplicate identity')
        if (not isinstance(o.quantity, Decimal) or not o.quantity.is_finite() or o.quantity <= 0
                or not isinstance(o.filled_quantity, Decimal) or not o.filled_quantity.is_finite()
                or not Decimal(0) <= o.filled_quantity <= o.quantity
                or not isinstance(o.status, str) or o.status not in STATUS_MAP):
            raise IntentIntegrityError('Replacement history has invalid order quantities or status')
        by_id[order_key] = o
        clients.add(o.client_order_id)
    return by_id


def assess_replacement_chain(journal: IntentJournal, broker: BrokerPort,
                             predecessor_client_id: str) -> ReplacementEvidence:
    """Verify a visible linked chain and activity sums; never certify finality.

    Requires reciprocal links in two complete broker-visible history passes and
    corroborates each assessed order by ID. Journal observations bind known links
    across restarts. History-only links require fresh evidence on each assessment.
    It cannot release reservations or establish that an order was never submitted.
    """
    prior = journal.get(predecessor_client_id)
    if prior is None or prior.status != 'REPLACED_REVIEW_REQUIRED':
        raise IntentIntegrityError('Replacement chain requires a reviewed predecessor')
    if not prior.broker_order_id or not prior.replaced_by_order_id:
        raise IntentIntegrityError('Predecessor replacement linkage unavailable')
    if broker.venue != journal.venue:
        raise IntentIntegrityError('Replacement broker venue mismatch')
    evidence = journal.observation_evidence()
    recorded_fills = evidence.fills
    recorded_intents = {order_id_key(intent.broker_order_id): intent
                        for intent in journal.list_intents() if intent.broker_order_id is not None}
    legacy_orders = {fill.broker_order_id for fill in recorded_fills.values() if fill.quantity is None}
    quantity_math = getcontext().copy()
    quantity_math.traps[Inexact] = True
    zero = Decimal(0)
    try:
        account = broker.get_account()
        if account.account_id != journal.account_id or account.status != 'ACTIVE' or account.currency != 'USD':
            raise IntentIntegrityError('Replacement broker account mismatch')
        first = _snapshot(broker)
        second = _snapshot(broker)
        if first.keys() != second.keys():
            raise IntentIntegrityError('Replacement order identity set changed')
        for oid, older in first.items():
            newer = second[oid]
            if _identity(older) != _identity(newer) or older.filled_quantity > newer.filled_quantity:
                raise IntentIntegrityError('Replacement evidence changed between reads')
        incoming = defaultdict(set)
        outgoing = defaultdict(set)
        for key, order in second.items():
            incoming[_link_key(order.replaced_by_order_id)].add(key)
            outgoing[_link_key(order.replaces_order_id)].add(key)
        current = second.get(order_id_key(prior.broker_order_id))
        if current is None or current.client_order_id != predecessor_client_id:
            raise IntentIntegrityError('Replacement predecessor missing from broker history')
        if (current.symbol != prior.symbol or current.side != prior.side
                or current.quantity != prior.quantity
                or current.order_type != prior.order_type or current.time_in_force != prior.time_in_force
                or current.status != 'replaced'
                or _link_key(current.replaced_by_order_id) != _link_key(prior.replaced_by_order_id)
                or current.filled_quantity < prior.observed_filled_quantity):
            raise IntentIntegrityError('Replacement predecessor contradicts durable intent')
        ids: list[str] = []
        clients: list[str] = []
        activity_ids: set[str] = set()
        total = zero
        seen: set[str] = set()
        while True:
            current_id = order_id_key(current.order_id)
            predecessor_id = _link_key(current.replaces_order_id)
            successor_id = _link_key(current.replaced_by_order_id)
            if current_id in seen or successor_id == current_id or successor_id in seen or len(seen) >= 100:
                raise IntentIntegrityError('Replacement chain cycle or depth budget exceeded')
            if current.order_id in legacy_orders:
                raise IntentIntegrityError('Legacy fill quantity is unverified for a replacement-chain order')
            seen.add(current_id)
            ids.append(current.order_id)
            clients.append(current.client_order_id)
            if current.symbol != prior.symbol or current.side != prior.side:
                raise IntentIntegrityError('Replacement successor changed symbol or side')
            if current.status not in STATUS_MAP or current.filled_quantity > current.quantity:
                raise IntentIntegrityError('Replacement status or filled quantity invalid')
            if current.status in ('new', 'accepted', 'pending_new', 'accepted_for_bidding', 'held', 'rejected') and current.filled_quantity:
                raise IntentIntegrityError('Replacement status contradicts fills')
            if current.status == 'filled' and current.filled_quantity != current.quantity:
                raise IntentIntegrityError('Replacement filled status contradicts quantity')
            if current.status == 'partially_filled' and not Decimal(0) < current.filled_quantity < current.quantity:
                raise IntentIntegrityError('Replacement partial status contradicts fills')
            if (predecessor_id is not None and predecessor_id not in second
                    or successor_id is not None and successor_id not in second):
                raise IntentIntegrityError('Replacement predecessor or successor not visible; no negative inference')
            if predecessor_id is not None:
                parent = second[predecessor_id]
                if parent.status != 'replaced' or (parent.symbol, parent.side) != (current.symbol, current.side):
                    raise IntentIntegrityError('Replacement predecessor status or terms contradict the link')
            if (incoming[current_id] != ({predecessor_id} if predecessor_id is not None else set())
                    or outgoing[current_id] != ({successor_id} if successor_id is not None else set())):
                raise IntentIntegrityError('Replacement links are incomplete, contradictory, or duplicated')
            if evidence.replacement_predecessors.get(current_id, predecessor_id) != predecessor_id:
                raise IntentIntegrityError('Replacement predecessor contradicts durable observation')
            recorded = recorded_intents.get(current_id)
            if recorded is not None and (
                (current.client_order_id, current.symbol, current.side, current.quantity,
                 current.order_type, current.time_in_force)
                != (recorded.client_order_id, recorded.symbol, recorded.side, recorded.quantity,
                    recorded.order_type, recorded.time_in_force)
                or current.filled_quantity < recorded.observed_filled_quantity
                or (recorded.status in FINAL_STATES and STATUS_MAP[current.status] != recorded.status)
                or (recorded.replaced_by_order_id is not None
                    and _link_key(recorded.replaced_by_order_id) != successor_id)
            ):
                raise IntentIntegrityError('Replacement order contradicts durable observation')
            direct = validate_order_lookup(broker.get_order_by_id(current.order_id), current.order_id)
            if (_identity(direct) != _identity(current) or direct.status != current.status
                    or direct.filled_quantity != current.filled_quantity
                    or direct.filled_avg_price != current.filled_avg_price):
                raise IntentIntegrityError('Direct replacement evidence differs from broker history')
            activities = broker.get_activities(order_id=current.order_id)
            qty = zero
            for a in activities:
                if (not isinstance(a, Activity)
                        or not isinstance(a.activity_id, str) or not a.activity_id
                        or a.activity_id in activity_ids or a.order_id != current.order_id
                        or a.symbol != prior.symbol or a.side != prior.side
                        or not isinstance(a.quantity, Decimal) or not a.quantity.is_finite() or a.quantity <= 0
                        or not isinstance(a.price, Decimal) or not a.price.is_finite() or a.price <= 0):
                    raise IntentIntegrityError('Replacement fill activity invalid or duplicated')
                recorded = recorded_fills.get(a.activity_id)
                if recorded is not None:
                    if recorded.broker_order_id != current.order_id:
                        raise IntentIntegrityError('Recorded fill ID belongs to a different broker order')
                    if recorded.quantity != a.quantity:
                        raise IntentIntegrityError('Recorded replacement-chain fill quantity changed')
                activity_ids.add(a.activity_id)
                qty = quantity_math.add(qty, a.quantity)
            if qty != current.filled_quantity:
                raise IntentIntegrityError('Replacement fill activity sum differs from broker order')
            total = quantity_math.add(total, qty)
            if current.status != 'replaced':
                if current.replaced_by_order_id is not None:
                    raise IntentIntegrityError('Unexplained replacement successor identifier')
                if any(order_id_key(fill.broker_order_id) in seen and fill_id not in activity_ids
                       for fill_id, fill in recorded_fills.items()):
                    raise IntentIntegrityError('Recorded replacement-chain fill evidence disappeared')
                terminal = current.status in ('filled', 'canceled', 'expired', 'rejected')
                return ReplacementEvidence(predecessor_client_id, tuple(ids), tuple(clients),
                                           total, tuple(sorted(activity_ids)), current.quantity,
                                           quantity_math.subtract(current.quantity, current.filled_quantity),
                                           terminal)
            if successor_id is None:
                raise IntentIntegrityError('Replacement order has no valid successor')
            current = second[successor_id]
    except BrokerError as exc:
        raise IntentIntegrityError('Replacement broker evidence unavailable') from exc
    except DecimalException as exc:
        raise IntentIntegrityError('Replacement share quantities cannot be reconciled exactly') from exc
