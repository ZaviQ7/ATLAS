import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from datetime import date
import atlas as a

class Lows(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(a.m,'ROOT',Path(tmp.name))
        root.start()
        self.addCleanup(root.stop)
        self.book = {'A':[-1000,70,.30,.32,2,2],'B':[71,1000,.68,.70,2,2]}

    def test_execution(self):
        probs,signal = a.choose(self.book,[69]*8+[75]*2)
        self.assertAlmostEqual(sum(probs.values()),1)
        self.assertIsNotNone(signal)
        item = dict(signal=signal,captured=1000)
        a.confirm(item,self.book,1300)
        self.assertIn('paper',item)
        for delay in [100,700]:
            other = dict(signal=signal,captured=1000)
            a.confirm(other,self.book,1000+delay)
            self.assertNotIn('paper',other)
        for bid,ask,size in [(.29,.33,2),(.30,.32,0)]:
            other = dict(signal=signal,captured=1000)
            q = {k:[0,0,bid,ask,size,size] for k in self.book}
            q['B']=[0,0,1-ask,1-bid,size,size]
            a.confirm(other,q,1300)
            self.assertNotIn('paper',other)

    def test_wrong_station(self):
        with patch.object(a.m,'markets',return_value=[dict(status='active',rules_primary='minimum temperature (CLIORD) The Weather Company')]):
            with self.assertRaises(ValueError):
                a.book('MIA',date.today())

    def test_timing(self):
        with self.assertRaises(ValueError):
            a.sample('ATL',date.today(),[dict(icaoId='KATL',obsTime=0)],1000)

    def test_settle(self):
        path=a.m.ROOT/'low-001.gz'
        a.store(path,dict(sites=dict(MIA=dict(captured=1,event='test',quotes=self.book))))
        rows=[dict(ticker=k,status='finalized',result=v) for k,v in zip('AB',['no','yes'])]
        with patch.object(a.m,'markets',return_value=rows[:1]):
            a.settle_one(100000)
        self.assertNotIn('winner',a.m.load(path)['sites']['MIA'])
        with patch.object(a.m,'markets',return_value=rows):
            a.settle_one(200000)
        self.assertEqual(a.m.load(path)['sites']['MIA']['winner'],'B')

    def test_budget(self):
        (a.m.ROOT/'day-001.gz').write_bytes(bytes(a.LIMIT))
        with self.assertRaises(RuntimeError):
            a.store(a.m.ROOT/'low-001.gz',{})
        self.assertEqual(a.m.CAP,224*1024)
