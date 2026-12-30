import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as Row
from unittest.mock import patch

import server
from account_trades import daily_realized_snapshot, INSTANT_MAGIC


class DailyGuardTests(unittest.TestCase):
    now=datetime(2026,1,2,0,0,4,tzinfo=timezone.utc)
    stamp=now.timestamp()
    account=(42,'Demo')

    def deal(self,profit,magic=0,age=1,kind=1):
        return Row(time=self.stamp-age,type=kind,profit=profit,commission=-1,swap=0,fee=0,magic=magic)

    def snapshot(self,deals,balance=940):
        return daily_realized_snapshot(deals,self.now,Row(balance=940),Row(balance=balance),123)

    def guard(self,row,age=0,account=None,preset=5):
        trades=dict(account=42,server='Demo',currency='USD',daily_realized=row)
        with patch.object(server,'account_trades',trades),patch.object(server,'state',{'daily_limit':1}), \
             patch.object(server.time,'time',return_value=self.stamp+age):
            return server.instant_daily_guard(account or self.account,dict(demo_budget=preset,daily_risk_percent=2))

    def test_full_history_and_utc_boundary(self):
        deals=[self.deal(-49,age=4),self.deal(-8,INSTANT_MAGIC),self.deal(0,123),
               self.deal(500,age=5),self.deal(500,kind=2)]+[self.deal(1)]*501
        result=self.guard(self.snapshot(deals))
        self.assertEqual([result[k] for k in ('manual','instant','other','net','allowance','remaining')],
                         [-50,-9,-1,-60,50,0])
        self.assertTrue(result['blocked'])
        self.assertIn('00:00 UTC',result['reason'])

    def test_limits_and_recovery(self):
        row=self.snapshot([self.deal(-19)])
        self.assertFalse(self.guard(row)['blocked'])
        self.assertEqual(self.guard(row)['remaining'],28)
        self.assertTrue(self.guard(row,preset=None)['blocked'])

    def test_ignore_unverified_or_stale_data(self):
        row=self.snapshot([self.deal(-59)])
        for age in (-1,21):
            self.assertIsNone(self.guard(row,age))
        self.assertIsNone(self.guard(row,account=(42,'Other')))
        self.assertIsNone(self.guard(dict(row,captured_at=self.stamp-5)))
        self.assertIsNone(self.snapshot([],balance=939))
        self.assertIsNone(self.snapshot([self.deal(float('nan'))]))
