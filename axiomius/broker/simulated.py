"""Deterministic conformance fixture; never uses a network or synthetic market quotes."""
from dataclasses import replace
from decimal import Decimal
from datetime import datetime, timezone
from broker.integrity import validate_order_lookup
from broker.port import (Account, Activity, BrokerEvidenceError, BrokerFillError, BrokerNotFound,
                         BrokerUnavailable, MarketClock, Order, OrderOutcomeUnknown, OrderRejected,
                         OrderRequest, Position, Quote)


class SimulatedBroker:
    venue = 'simulated'

    def __init__(self, *, cash=Decimal('100000')):
        self.cash = cash
        self.quotes = {}
        self.orders = {}
        self.positions = {}
        self.activities = []
        self.ambiguous_next_submit = False
        self.unavailable = False
        self.clock = MarketClock(True, '2026-01-05T15:00:00Z', '2026-01-06T14:30:00Z', '2026-01-05T21:00:00Z')

    def _online(self):
        if self.unavailable:
            raise BrokerUnavailable('Simulated broker unavailable')

    def set_quote(self, quote):
        self.quotes[quote.symbol] = quote

    def get_account(self):
        self._online()
        value = sum((p.market_value for p in self.get_positions()), Decimal('0'))
        return Account('SIM-ACCOUNT', 'USD', self.cash, self.cash + value, self.cash, 'ACTIVE')

    def get_positions(self):
        self._online()
        result = []
        for symbol, (qty, basis) in self.positions.items():
            if qty:
                if symbol not in self.quotes:
                    raise BrokerUnavailable('No quote for simulated mark')
                quote = self.quotes[symbol]
                result.append(Position(symbol, qty, basis, qty * (quote.bid + quote.ask) / 2))
        return tuple(sorted(result, key=lambda p: p.symbol))

    def get_clock(self):
        self._online()
        return replace(self.clock, timestamp=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))

    def get_latest_quote(self, symbol):
        self._online()
        if symbol not in self.quotes:
            raise BrokerUnavailable(f'No scripted quote: {symbol}')
        return self.quotes[symbol]

    def get_orders(self):
        self._online()
        return tuple(self.orders.values())

    def get_order_history_complete(self):
        """Entire scripted simulator order history; simulation only."""
        return self.get_orders()

    def get_order_history_window(self, start, end):
        """Complete scripted order history; no broker pagination/retention simulation."""
        return self.get_order_history_complete()

    def get_order_history_since(self, start):
        """Scripted broker retains complete history; start is ignored in simulation."""
        return self.get_order_history_complete()

    def get_order_by_client_order_id(self, client_order_id):
        self._online()
        return self.orders.get(client_order_id)

    def get_order_by_id(self, order_id: str) -> Order:
        self._online()
        if not isinstance(order_id, str) or not order_id or order_id != order_id.strip():
            raise ValueError('order_id must be a nonempty string without surrounding whitespace')
        matches = [order for order in self.orders.values() if order.order_id == order_id]
        if not matches:
            raise BrokerNotFound('Order not visible in simulated broker')
        if len(matches) != 1:
            raise BrokerEvidenceError('Duplicate simulated broker order ID')
        return validate_order_lookup(matches[0], order_id)

    def get_activities(self, *, order_id=None, max_pages=100):
        self._online()
        if order_id is not None and (not isinstance(order_id, str) or not order_id or order_id != order_id.strip()):
            raise ValueError('order_id must be a nonempty string without surrounding whitespace')
        if type(max_pages) is not int or not 1 <= max_pages <= 100:
            raise ValueError('Activity page budget must be 1..100')
        activities = tuple(a for a in self.activities if order_id is None or a.order_id == order_id)
        if len(activities) > (max_pages - 1) * 100:
            raise BrokerUnavailable('Activity history exceeds page safety limit')
        return activities

    def submit_order(self, request: OrderRequest):
        self._online()
        if request.client_order_id in self.orders:
            raise OrderRejected('Duplicate client order ID')
        order = Order('SIM-' + str(len(self.orders) + 1), request.client_order_id,
                      request.symbol, request.side, request.quantity, Decimal('0'), 'new', None,
                      None, request.order_type, request.time_in_force)
        self.orders[request.client_order_id] = order
        if self.ambiguous_next_submit:
            self.ambiguous_next_submit = False
            raise OrderOutcomeUnknown('Submission accepted but response lost')
        return order

    def fill(self, client_order_id, qty, price, *, timestamp='2026-01-05T15:01:00Z'):
        self._online()
        order = self.orders[client_order_id]
        if order.status in ('canceled', 'filled') or qty <= 0 or order.filled_quantity + qty > order.quantity:
            raise ValueError('Invalid fill')
        if not isinstance(qty, Decimal) or not isinstance(price, Decimal) or price <= 0:
            raise ValueError('Fill quantity and price require positive Decimal')
        sign = Decimal('1') if order.side == 'buy' else Decimal('-1')
        held, basis = self.positions.get(order.symbol, (Decimal('0'), Decimal('0')))
        if sign < 0 and held < qty:
            raise BrokerFillError('Insufficient position at simulated fill')
        if sign > 0 and self.cash < qty * price:
            raise BrokerFillError('Insufficient cash at simulated fill')
        new_qty = held + sign * qty
        new_basis = (held * basis + qty * price) / new_qty if sign > 0 and new_qty else (basis if new_qty else Decimal('0'))
        self.positions[order.symbol] = (new_qty, new_basis)
        self.cash -= sign * qty * price
        total = order.filled_quantity + qty
        average = ((order.filled_avg_price or Decimal('0')) * order.filled_quantity + price * qty) / total
        updated = replace(order, filled_quantity=total, filled_avg_price=average,
                          status='filled' if total == order.quantity else 'partially_filled')
        self.orders[client_order_id] = updated
        self.activities.append(Activity('SIM-ACT-' + str(len(self.activities) + 1), order.order_id,
                                        order.symbol, order.side, qty, price, timestamp))
        return updated

    def cancel_order(self, order_id):
        self._online()
        for client_id, order in self.orders.items():
            if order.order_id == order_id and order.status not in ('filled', 'canceled'):
                self.orders[client_id] = replace(order, status='canceled')
                return
        raise OrderRejected('Order not cancelable')
