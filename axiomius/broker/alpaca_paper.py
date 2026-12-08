"""Authenticated, strictly read-only Alpaca PAPER adapter. No POST/DELETE operations."""
import json
import os
from datetime import datetime, timezone, timedelta
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation
from uuid import UUID

from broker.integrity import validate_order_lookup
from broker.port import (Account, Activity, BrokerAuthenticationError, BrokerError, BrokerEvidenceError,
                         BrokerNotFound, BrokerUnavailable, MarketClock, Order, Position, Quote,
                         TradingDisabled)

PAPER = 'https://paper-api.alpaca.markets'
DATA = 'https://data.alpaca.markets'


def _decimal(value, name):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise BrokerUnavailable(f'Invalid broker {name}') from exc
    if not result.is_finite():
        raise BrokerUnavailable(f'Non-finite broker {name}')
    return result


def _order_id(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError('Alpaca order ID must be a hyphenated UUID')
    try:
        canonical = str(UUID(value))
    except ValueError:
        raise ValueError('Alpaca order ID must be a hyphenated UUID') from None
    if value.lower() != canonical:
        raise ValueError('Alpaca order ID must be a hyphenated UUID')
    return canonical


def _lookup_decimal(value, name):
    if type(value) not in (str, int, Decimal):
        raise BrokerEvidenceError(f'Invalid broker {name}')
    try:
        return _decimal(value, name)
    except BrokerUnavailable:
        raise BrokerEvidenceError(f'Invalid broker {name}') from None


def _unique_json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise BrokerEvidenceError('Duplicate field in broker JSON response')
    return result


def _invalid_json_number(_):
    raise BrokerEvidenceError('Nonfinite numeric literal in broker JSON response')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise BrokerUnavailable('Broker redirect refused')


class AlpacaPaperReadOnly:
    venue = 'alpaca_paper'

    def __init__(self, key_id, secret_key, *, transport=None, timeout=10, stock_feed='iex'):
        if not key_id or not secret_key:
            raise ValueError('Paper credentials required')
        if stock_feed not in ('iex', 'sip', 'delayed_sip'):
            raise ValueError('Unsupported stock feed')
        if timeout <= 0:
            raise ValueError('timeout must be positive')
        self._headers = {'APCA-API-KEY-ID': key_id, 'APCA-API-SECRET-KEY': secret_key,
                         'Accept': 'application/json'}
        self.timeout = timeout
        self.stock_feed = stock_feed
        self._transport = self._request if transport is None else transport
        if not callable(self._transport):
            raise TypeError("transport must be callable")

    @classmethod
    def from_environment(cls, **kwargs):
        return cls(os.environ.get('APCA_API_KEY_ID'), os.environ.get('APCA_API_SECRET_KEY'), **kwargs)

    def _request(self, url):
        # Do not log or reflect broker bodies/headers; URLs are restricted by _get.
        req = urllib.request.Request(url, headers=self._headers, method='GET')
        try:
            with urllib.request.build_opener(_NoRedirect()).open(req, timeout=self.timeout) as response:
                if response.status != 200:
                    raise BrokerUnavailable(f'Broker HTTP {response.status}')
                # JSON numeric literals must never pass through binary float.
                payload = response.read(4_000_001)
                if len(payload) > 4_000_000:
                    raise BrokerUnavailable('Broker response too large')
                return json.loads(payload, parse_float=Decimal, object_pairs_hook=_unique_json_object,
                                  parse_constant=_invalid_json_number)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise BrokerAuthenticationError(f'Broker HTTP {exc.code}: authentication or permission denied') from None
            if exc.code == 404:
                raise BrokerNotFound('Broker HTTP 404: resource not found') from None
            raise BrokerUnavailable(f'Broker HTTP {exc.code}') from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise BrokerEvidenceError('Malformed broker JSON response') from None
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            raise BrokerUnavailable('Broker transport or JSON failure') from exc

    def _get(self, base, path, params=None):
        if base not in (PAPER, DATA) or not path.startswith('/') or '://' in path:
            raise ValueError('Invalid fixed broker endpoint')
        url = base + path + ('?' + urllib.parse.urlencode(params) if params else '')
        try:
            return self._transport(url)
        except BrokerError:
            raise
        except Exception as exc:
            raise BrokerUnavailable('Broker transport failed') from exc

    def get_account(self):
        x = self._get(PAPER, '/v2/account')
        try:
            account_id = x['id']
            if not isinstance(account_id, str) or not account_id or account_id != account_id.strip():
                raise BrokerEvidenceError('Invalid broker account identity')
            return Account(account_id, str(x['currency']), _decimal(x['cash'], 'cash'),
                           _decimal(x['equity'], 'equity'), _decimal(x['buying_power'], 'buying_power'), str(x['status']))
        except (KeyError, TypeError) as exc:
            raise BrokerUnavailable('Invalid broker account response') from exc

    def get_positions(self):
        rows = self._get(PAPER, '/v2/positions')
        if not isinstance(rows, list):
            raise BrokerUnavailable('Invalid broker positions response')
        try:
            return tuple(Position(str(x['symbol']), _decimal(x['qty'], 'qty'),
                                  _decimal(x['avg_entry_price'], 'avg_entry_price'),
                                  _decimal(x['market_value'], 'market_value')) for x in rows)
        except (KeyError, TypeError) as exc:
            raise BrokerUnavailable('Invalid broker position') from exc

    def get_clock(self):
        x = self._get(PAPER, '/v2/clock')
        try:
            if type(x['is_open']) is not bool:
                raise TypeError('Invalid clock boolean')
            return MarketClock(x['is_open'], str(x['timestamp']), str(x['next_open']), str(x['next_close']))
        except (KeyError, TypeError) as exc:
            raise BrokerUnavailable('Invalid broker clock') from exc

    def get_latest_quote(self, symbol):
        # Explicitly stocks only. Crypto quote routing requires a separate asset adapter.
        if not symbol or not symbol.isascii() or not symbol.replace('.', '').isalpha():
            raise ValueError('Equity ticker required (crypto unsupported in Rev.3)')
        x = self._get(DATA, '/v2/stocks/' + urllib.parse.quote(symbol, safe='') + '/quotes/latest',
                      {'feed': self.stock_feed})
        from broker.market_data import QuoteQualityError, checked_quote
        if not isinstance(x, dict) or not isinstance(x.get('quote'), dict):
            raise QuoteQualityError('MALFORMED_QUOTE')
        q = x['quote']
        return checked_quote(symbol, q.get('bp'), q.get('ap'), q.get('t'),
                             bid_size=q.get('bs'), ask_size=q.get('as'))

    def get_verified_quote(self, symbol, *, as_of, max_age, max_future_skew=None):
        """Live quote read with an explicit caller-supplied freshness budget."""
        from broker.market_data import validate_quote
        from datetime import timedelta
        quote = self.get_latest_quote(symbol)
        return validate_quote(quote, as_of=as_of, max_age=max_age,
                              max_future_skew=(timedelta(seconds=2) if max_future_skew is None
                                               else max_future_skew))

    def get_stock_bars(self, symbol, *, start, end, timeframe='1Min',
                       adjustment='raw', max_pages=100, page_size=1000):
        """Complete, strictly ascending Alpaca v2 stock bars for one symbol.

        No synthetic bars or gap filling. Empty data is a valid empty interval,
        not evidence that a market was open or that every minute traded.
        """
        from broker.market_data import broker_time, broker_time_order_key, parse_stock_bar, stock_symbol
        from datetime import timezone
        stock_symbol(symbol)
        begin, finish = broker_time_order_key(start), broker_time_order_key(end)
        if begin >= finish:
            raise ValueError('start must precede end')
        if timeframe not in ('1Min', '5Min', '15Min', '1Hour', '1Day'):
            raise ValueError('Unsupported explicit bar timeframe')
        if adjustment not in ('raw', 'split', 'dividend', 'all'):
            raise ValueError('Invalid adjustment')
        if type(max_pages) is not int or not 1 <= max_pages <= 1000:
            raise ValueError('max_pages must be 1..1000')
        if type(page_size) is not int or not 1 <= page_size <= 10000:
            raise ValueError('page_size must be 1..10000')
        results, tokens, token, previous = [], set(), None, None
        for _ in range(max_pages):
            params = {'start': start, 'end': end, 'timeframe': timeframe,
                      'adjustment': adjustment, 'feed': self.stock_feed,
                      'limit': page_size, 'sort': 'asc'}
            if token is not None:
                params['page_token'] = token
            response = self._get(DATA, '/v2/stocks/' + urllib.parse.quote(symbol, safe='') + '/bars', params)
            if not isinstance(response, dict):
                raise BrokerUnavailable('Invalid stock bar page')
            # Alpaca may encode an empty interval as null bars. Both null and
            # [] mean no observations, never artificial zero-volume bars.
            if 'bars' not in response:
                raise BrokerUnavailable('Stock bar page missing bars field')
            rows = response['bars']
            if rows is None:
                rows = []
            if not isinstance(rows, list):
                raise BrokerUnavailable('Invalid stock bar page')
            if 'next_page_token' not in response:
                raise BrokerUnavailable('Stock bar page missing completion token')
            if len(rows) > page_size:
                raise BrokerUnavailable('Stock bar page exceeds limit')
            next_token = response.get('next_page_token')
            if next_token is not None and (not isinstance(next_token, str) or not next_token or next_token in tokens):
                raise BrokerUnavailable('Invalid or repeated bar page token')
            if next_token and not rows:
                raise BrokerUnavailable('Empty stock bar page with continuation')
            for raw in rows:
                bar = parse_stock_bar(symbol, raw)
                moment = broker_time_order_key(bar.timestamp)
                if moment < begin or moment > finish or (previous is not None and moment <= previous):
                    raise BrokerUnavailable('Stock bars out of requested interval or sequence')
                previous = moment
                results.append(bar)
            if next_token is None:
                return tuple(results)
            tokens.add(next_token)
            token = next_token
        raise BrokerUnavailable('Stock bar pagination exceeded safety bound')

    @staticmethod
    def _order(x):
        try:
            price = x.get('filled_avg_price')
            successor = x.get('replaced_by')
            predecessor = x.get('replaces')
            for link in (successor, predecessor):
                if link is not None and (not isinstance(link, str) or not link or link != link.strip()):
                    raise BrokerEvidenceError('Invalid broker history replacement link')
            return Order(str(x['id']), str(x['client_order_id']), str(x['symbol']),
                         str(x['side']), _decimal(x['qty'], 'order qty'),
                         _decimal(x['filled_qty'], 'filled qty'), str(x['status']),
                         _decimal(price, 'fill price') if price is not None else None,
                         successor,
                         str(x['type']) if x.get('type') is not None else None,
                         str(x['time_in_force']) if x.get('time_in_force') is not None else None,
                         predecessor)
        except (KeyError, TypeError) as exc:
            raise BrokerUnavailable('Invalid broker order') from exc

    def get_order_by_client_order_id(self, client_order_id):
        if not client_order_id:
            raise ValueError('client_order_id required')
        # 404 aligns with BrokerPort's optional lookup. Recovery still treats None
        # as UNKNOWN, never authority to submit again.
        try:
            return self._order(self._get(PAPER, '/v2/orders:by_client_order_id',
                                         {'client_order_id': client_order_id}))
        except BrokerNotFound:
            return None

    def get_order_by_id(self, order_id: str) -> Order:
        """Inspect a single US equity share order through Alpaca's paper GET."""
        requested = _order_id(order_id)
        x = self._get(PAPER, f'/v2/orders/{requested}', {'nested': 'false'})
        if not isinstance(x, dict):
            raise BrokerEvidenceError('Invalid broker order response')
        if (x.get('asset_class') != 'us_equity' or x.get('order_class') not in ('', 'simple')
                or x.get('legs') not in (None, []) or x.get('notional') is not None
                or x.get('group_id') is not None or x.get('group_role') is not None):
            raise BrokerEvidenceError('Unsupported broker order shape')

        order_type = x.get('order_type', x.get('type'))
        if (order_type not in ('market', 'limit', 'stop', 'stop_limit', 'trailing_stop')
                or x.get('type') not in (None, order_type)
                or x.get('time_in_force') not in ('day', 'gtc', 'ioc', 'fok', 'opg', 'cls')):
            raise BrokerEvidenceError('Unsupported or contradictory broker order terms')
        try:
            price = x['filled_avg_price']
            successor = x.get('replaced_by')
            predecessor = x.get('replaces')
            order = Order(
                order_id=_order_id(x['id']),
                client_order_id=x['client_order_id'],
                symbol=x['symbol'],
                side=x['side'],
                quantity=_lookup_decimal(x['qty'], 'order quantity'),
                filled_quantity=_lookup_decimal(x['filled_qty'], 'filled quantity'),
                status=x['status'],
                filled_avg_price=None if price is None else _lookup_decimal(price, 'average fill price'),
                replaced_by_order_id=None if successor is None else _order_id(successor),
                order_type=order_type,
                time_in_force=x['time_in_force'],
                replaces_order_id=None if predecessor is None else _order_id(predecessor),
            )
        except (KeyError, ValueError):
            raise BrokerEvidenceError('Malformed broker order identity or fields') from None
        return validate_order_lookup(order, requested)

    def get_orders(self):
        # Includes closed orders as well as open (bounded recent history only).
        rows = self._get(PAPER, '/v2/orders', {'status': 'all', 'limit': 500, 'direction': 'desc'})
        if not isinstance(rows, list) or len(rows) == 500:
            raise BrokerUnavailable('Order history incomplete or unbounded: refusing snapshot')
        return tuple(self._order(x) for x in rows)

    def get_order_history_complete(self):
        """Exhaust broker-visible order history using Alpaca order-ID cursors.

        A short page is NOT proof of completion. Every page is followed by a
        cursor request until an empty page is received. This validates API
        pagination, not indefinite server-side retention or snapshot atomicity.
        All errors refuse the entire scan; partial history is never returned.
        """
        orders, ids, clients, cursors = [], set(), set(), set()
        before = None
        for _ in range(10000):
            params = {'status': 'all', 'limit': 500, 'direction': 'desc', 'nested': 'false'}
            if before is not None:
                params['before_order_id'] = before
            rows = self._get(PAPER, '/v2/orders', params)
            if not isinstance(rows, list) or len(rows) > 500:
                raise BrokerUnavailable('Invalid broker order-history page')
            if not rows:
                return tuple(orders)
            if any(not isinstance(row, dict) for row in rows):
                raise BrokerUnavailable('Invalid broker order-history entry')
            parsed = [self._order(row) for row in rows]
            for item in parsed:
                if not item.order_id or not item.client_order_id or item.order_id in ids or item.client_order_id in clients:
                    raise BrokerUnavailable('Duplicate or missing order identity in history')
                ids.add(item.order_id)
                clients.add(item.client_order_id)
                orders.append(item)
            cursor = parsed[-1].order_id
            if cursor == before or cursor in cursors:
                raise BrokerUnavailable('Order-history cursor did not advance')
            cursors.add(cursor)
            before = cursor
        raise BrokerUnavailable('Order history exceeded pagination safety limit')

    def get_order_history_window(self, start: str, end: str) -> tuple[Order, ...]:
        """Read a bounded, *exclusive* Alpaca time interval, never a truncated page.

        Overlaps preserve exact split-boundary orders. Excessively dense intervals
        fail closed rather than treating an API-limited result as complete.
        All responses are API-visible evidence, not proof of broker retention.
        """
        def parse(value: str) -> datetime:
            try:
                dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if dt.tzinfo is None or dt.utcoffset() != timedelta(0):
                    raise ValueError('UTC required')
                return dt
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError('UTC order-history time required') from exc

        begin, finish = parse(start), parse(end)
        if begin >= finish:
            raise ValueError('Order-history start must precede end')
        found: dict[str, Order] = {}
        client_ids: dict[str, str] = {}
        count = 0
        # A single scan is limited to 40 requests. Two assessments leave
        # headroom within the documented 200 requests/minute account budget.
        def scan(left: datetime, right: datetime, depth: int) -> None:
            nonlocal count
            if count >= 40:
                raise BrokerUnavailable('Scoped order scan request budget exhausted')
            count += 1
            fmt = lambda t: t.isoformat(timespec='microseconds').replace('+00:00', 'Z')
            rows = self._get(PAPER, '/v2/orders', {
                'status': 'all', 'limit': 500, 'direction': 'desc', 'nested': 'false',
                'after': fmt(left), 'until': fmt(right)})
            if not isinstance(rows, list) or len(rows) > 500 or any(not isinstance(x, dict) for x in rows):
                raise BrokerUnavailable('Invalid scoped order-history page')
            if len(rows) == 500:
                span = right - left
                if depth >= 32 or span <= timedelta(microseconds=4):
                    raise BrokerUnavailable('Order density cannot be safely subdivided')
                center = left + span / 2
                overlap = min(timedelta(seconds=60), span / 8)
                if not (left < center - overlap < center + overlap < right):
                    raise BrokerUnavailable('Order-history subdivision cannot progress')
                scan(left, center + overlap, depth + 1)
                scan(center - overlap, right, depth + 1)
                return
            for raw in rows:
                item = self._order(raw)
                if not item.order_id or not item.client_order_id:
                    raise BrokerUnavailable('Missing broker order identity')
                old = found.get(item.order_id)
                invariant = lambda o: (o.order_id, o.client_order_id, o.symbol, o.side,
                                       o.quantity, o.order_type, o.time_in_force)
                if old is not None and invariant(old) != invariant(item):
                    raise BrokerUnavailable('Immutable order identity changed in overlapping windows')
                if item.client_order_id in client_ids and client_ids[item.client_order_id] != item.order_id:
                    raise BrokerUnavailable('Duplicate client order ID in scoped history')
                # Allow mutable status/fills to progress, but reject regression;
                # order-state transition rules are also checked at continuity.
                if old is not None:
                    from order_control.journal import STATUS_MAP, FINAL_STATES, _validated_observation
                    if (old.status not in STATUS_MAP or item.status not in STATUS_MAP or
                            item.filled_quantity < old.filled_quantity):
                        raise BrokerUnavailable('Conflicting overlapping order observations')
                    if STATUS_MAP[old.status] in FINAL_STATES and (
                            old.status != item.status or old.filled_quantity != item.filled_quantity):
                        raise BrokerUnavailable('Final order changed in overlapping observations')
                    try:
                        _validated_observation(prior_status=STATUS_MAP[old.status],
                            prior_order_id=old.order_id, prior_filled=old.filled_quantity,
                            quantity=old.quantity, broker_id=item.order_id,
                            broker_status=item.status, filled=item.filled_quantity,
                            replacement_id=item.replaced_by_order_id)
                    except Exception as exc:
                        raise BrokerUnavailable('Overlapping order state inconsistent') from exc
                found[item.order_id] = item
                client_ids[item.client_order_id] = item.order_id
        scan(begin, finish, 0)
        return tuple(found.values())

    def get_order_history_since(self, start: str) -> tuple[Order, ...]:
        """Compatibility read; not used as a dispatch continuity proof."""
        return self.get_order_history_window(start, (
            datetime.now(timezone.utc) + timedelta(days=1)).isoformat().replace('+00:00','Z'))

    def get_activities(self, *, order_id=None):
        """Complete bounded FILL pages. Use order_id for order attribution.

        An account-wide snapshot remains intentionally bounded; no caller may
        infer account-wide completeness after its 100-page safety ceiling.
        """
        if order_id is not None and (not isinstance(order_id, str) or not order_id):
            raise ValueError('order_id must be a nonempty string')
        result, seen, token = [], set(), None
        for _ in range(100):
            params = {'direction': 'desc', 'page_size': 100}
            if order_id is not None:
                params['order_id'] = order_id
            if token:
                params['page_token'] = token
            rows = self._get(PAPER, '/v2/account/activities/FILL', params)
            if not isinstance(rows, list) or len(rows) > 100:
                raise BrokerUnavailable('Invalid activity page')
            for x in rows:
                try:
                    activity = Activity(str(x['id']), str(x['order_id']), str(x['symbol']),
                                        str(x['side']), _decimal(x['qty'], 'fill qty'),
                                        _decimal(x['price'], 'fill price'), str(x['transaction_time']))
                except (KeyError, TypeError) as exc:
                    raise BrokerUnavailable('Invalid fill activity') from exc
                if not activity.activity_id or activity.activity_id in seen:
                    raise BrokerUnavailable('Duplicate or invalid fill activity across pages')
                if order_id is not None and activity.order_id != order_id:
                    raise BrokerUnavailable('Broker ignored order_id activity filter')
                seen.add(activity.activity_id)
                result.append(activity)
            if len(rows) < 100:
                return tuple(result)
            try:
                new_token = str(rows[-1]['id'])
            except (KeyError, TypeError) as exc:
                raise BrokerUnavailable('Activity page missing token') from exc
            if new_token == token or not new_token:
                raise BrokerUnavailable('Activity pagination did not advance')
            token = new_token
        raise BrokerUnavailable('Activity history exceeds page safety limit')

    def submit_order(self, request):
        raise TradingDisabled('Rev.3 Alpaca paper adapter is read-only')

    def cancel_order(self, order_id):
        raise TradingDisabled('Rev.3 Alpaca paper adapter is read-only')
