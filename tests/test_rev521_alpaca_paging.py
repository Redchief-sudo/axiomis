"""Scripted Alpaca GET responses only; never real or fabricated broker evidence."""
from __future__ import annotations
import sys
import unittest
from decimal import Decimal as D
from pathlib import Path
from urllib.parse import parse_qs, urlparse
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.port import BrokerUnavailable


def order(n):
    return {'id': 'order-'+str(n), 'client_order_id': 'client-'+str(n), 'symbol': 'SPY',
            'side': 'buy', 'qty': '1.000', 'filled_qty': '0', 'status': 'new',
            'filled_avg_price': None, 'type':'market','time_in_force':'day'}


class AlpacaPagingTests(unittest.TestCase):
    def make_broker(self, callback):
        return AlpacaPaperReadOnly('test-key','test-secret',transport=callback)

    def test_1050_orders_across_id_cursor_pages(self):
        ids = list(range(1050, 0, -1))
        queries=[]
        def transport(url):
            u=urlparse(url)
            self.assertEqual(u.path,'/v2/orders')
            q=parse_qs(u.query)
            self.assertEqual(q['status'],['all'])
            self.assertEqual(q['limit'],['500'])
            self.assertEqual(q['direction'],['desc'])
            self.assertNotIn('after',q)
            self.assertNotIn('until',q)
            queries.append(q)
            before=q.get('before_order_id', ['order-1051'])[0]
            n=int(before.split('-')[-1])
            return [order(i) for i in ids if i<n][:500]
        results=self.make_broker(transport).get_order_history_complete()
        self.assertEqual(len(results),1050)
        self.assertEqual([r.order_id for r in results],['order-'+str(i) for i in ids])
        self.assertEqual(len(queries),4)
        self.assertEqual(queries[1]['before_order_id'],['order-551'])
        self.assertEqual(queries[2]['before_order_id'],['order-51'])
        self.assertEqual(queries[3]['before_order_id'],['order-1'])

    def test_short_page_is_not_assumed_final(self):
        calls=[]
        def transport(url):
            q=parse_qs(urlparse(url).query)
            calls.append(q)
            if len(calls)==1: return [order(5),order(4)]
            if len(calls)==2: return [order(3)]
            return []
        actual=self.make_broker(transport).get_order_history_complete()
        self.assertEqual(len(actual),3)
        self.assertEqual(len(calls),3)

    def test_repeated_page_refuses(self):
        count=[0]
        def transport(url):
            count[0]+=1
            return [order(1)]
        with self.assertRaisesRegex(BrokerUnavailable,'Duplicate'):
            self.make_broker(transport).get_order_history_complete()
        self.assertEqual(count[0],2)

    def test_duplicate_client_id_different_order_refuses(self):
        def transport(url):
            other=order(1)
            other['id']='other-id'
            return [order(1),other]
        with self.assertRaisesRegex(BrokerUnavailable,'Duplicate'):
            self.make_broker(transport).get_order_history_complete()

    def test_malformed_page_fails_closed(self):
        for result in (None, {}, [None], [order(1)]*2):
            with self.subTest(result=result):
                with self.assertRaises((BrokerUnavailable,TypeError)):
                    self.make_broker(lambda _:result).get_order_history_complete()

if __name__=='__main__': unittest.main()
