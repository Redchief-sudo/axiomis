"""Rev.5.2.2.3 read-only replacement-chain evidence assessment.

An exhaustive broker-visible history is NOT proof of retention, atomicity, or
absence of a late order. This module never releases a reservation, modifies
journal states, or authorizes dispatch.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, DecimalException, Inexact, getcontext

from broker.port import Activity, BrokerError, BrokerPort, Order
from order_control.journal import IntentIntegrityError, IntentJournal, STATUS_MAP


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


def _identity(o: Order) -> tuple:
    return (o.order_id, o.client_order_id, o.symbol, o.side, o.quantity,
            o.order_type, o.time_in_force, o.replaced_by_order_id)


def _snapshot(broker: BrokerPort) -> dict[str, Order]:
    rows = broker.get_order_history_complete()
    by_id: dict[str, Order] = {}
    clients: set[str] = set()
    for o in rows:
        if (not isinstance(o, Order) or not o.order_id or not o.client_order_id
                or o.order_id in by_id or o.client_order_id in clients):
            raise IntentIntegrityError('Replacement history has duplicate or invalid identity')
        if (not isinstance(o.quantity, Decimal) or not o.quantity.is_finite() or o.quantity <= 0
                or not isinstance(o.filled_quantity, Decimal) or not o.filled_quantity.is_finite()
                or not Decimal(0) <= o.filled_quantity <= o.quantity
                or o.status not in STATUS_MAP):
            raise IntentIntegrityError('Replacement history has invalid order quantities or status')
        by_id[o.order_id] = o
        clients.add(o.client_order_id)
    return by_id


def assess_replacement_chain(journal: IntentJournal, broker: BrokerPort,
                             predecessor_client_id: str) -> ReplacementEvidence:
    """Verify a visible linked chain and activity sums; never certify finality.

    Requires all chain links in two complete broker-visible history passes.
    Since the broker contract lacks order-ID lookup, this is expensive and may
    fail closed when broker history is truncated; it MUST NOT be used to release
    reservations or to conclude that an unknown order was never submitted.
    """
    prior = journal.get(predecessor_client_id)
    if prior is None or prior.status != 'REPLACED_REVIEW_REQUIRED':
        raise IntentIntegrityError('Replacement chain requires a reviewed predecessor')
    if not prior.broker_order_id or not prior.replaced_by_order_id:
        raise IntentIntegrityError('Predecessor replacement linkage unavailable')
    if broker.venue != journal.venue:
        raise IntentIntegrityError('Replacement broker venue mismatch')
    recorded_fill_owners = journal.observed_fill_owners()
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
        current = second.get(prior.broker_order_id)
        if current is None or current.client_order_id != predecessor_client_id:
            raise IntentIntegrityError('Replacement predecessor missing from broker history')
        if (current.symbol != prior.symbol or current.side != prior.side
                or current.quantity != prior.quantity
                or current.order_type != prior.order_type or current.time_in_force != prior.time_in_force
                or current.status != 'replaced'
                or current.replaced_by_order_id != prior.replaced_by_order_id
                or current.filled_quantity < prior.observed_filled_quantity):
            raise IntentIntegrityError('Replacement predecessor contradicts durable intent')
        ids: list[str] = []
        clients: list[str] = []
        activity_ids: set[str] = set()
        recorded_quantities: dict[str, Decimal] = {}
        total = zero
        seen: set[str] = set()
        while True:
            if current.order_id in seen or len(seen) >= 100:
                raise IntentIntegrityError('Replacement chain cycle or depth budget exceeded')
            seen.add(current.order_id)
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
            activities = broker.get_activities(order_id=current.order_id)
            qty = zero
            recorded_qty = zero
            for a in activities:
                if (not isinstance(a, Activity)
                        or not isinstance(a.activity_id, str) or not a.activity_id
                        or a.activity_id in activity_ids or a.order_id != current.order_id
                        or a.symbol != prior.symbol or a.side != prior.side
                        or not isinstance(a.quantity, Decimal) or not a.quantity.is_finite() or a.quantity <= 0
                        or not isinstance(a.price, Decimal) or not a.price.is_finite() or a.price <= 0):
                    raise IntentIntegrityError('Replacement fill activity invalid or duplicated')
                recorded_order_id = recorded_fill_owners.get(a.activity_id)
                if recorded_order_id is not None:
                    if recorded_order_id != current.order_id:
                        raise IntentIntegrityError('Recorded fill ID belongs to a different broker order')
                    recorded_qty = quantity_math.add(recorded_qty, a.quantity)
                activity_ids.add(a.activity_id)
                qty = quantity_math.add(qty, a.quantity)
            if qty != current.filled_quantity:
                raise IntentIntegrityError('Replacement fill activity sum differs from broker order')
            total = quantity_math.add(total, qty)
            recorded_quantities[current.order_id] = recorded_qty
            if current.status != 'replaced':
                if current.replaced_by_order_id is not None:
                    raise IntentIntegrityError('Unexplained replacement successor identifier')
                if any(order_id in seen and fill_id not in activity_ids
                       for fill_id, order_id in recorded_fill_owners.items()):
                    raise IntentIntegrityError('Recorded replacement-chain fill evidence disappeared')
                for intent in journal.list_intents():
                    if (intent.broker_order_id in recorded_quantities
                            and recorded_quantities[intent.broker_order_id] != intent.observed_filled_quantity):
                        raise IntentIntegrityError('Recorded replacement-chain fill quantity changed')
                terminal = current.status in ('filled', 'canceled', 'expired', 'rejected')
                return ReplacementEvidence(predecessor_client_id, tuple(ids), tuple(clients),
                                           total, tuple(sorted(activity_ids)), current.quantity,
                                           quantity_math.subtract(current.quantity, current.filled_quantity),
                                           terminal)
            successor_id = current.replaced_by_order_id
            if not successor_id or successor_id == current.order_id:
                raise IntentIntegrityError('Replacement order has no valid successor')
            successor = second.get(successor_id)
            if successor is None:
                raise IntentIntegrityError('Replacement successor not visible; no negative inference')
            current = successor
    except BrokerError as exc:
        raise IntentIntegrityError('Replacement broker evidence unavailable') from exc
    except DecimalException as exc:
        raise IntentIntegrityError('Replacement share quantities cannot be reconciled exactly') from exc
