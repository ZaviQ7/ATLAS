import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import arena as a

class Arena(unittest.TestCase):
    def setUp(self):
        self.now=100000
        self.book={'A':[-1000,79,.88,.93,10,10],'B':[80,1000,.08,.11,10,10]}
        self.item=dict(quotes=self.book,probs={'A':.382,'B':.618},captured=self.now,late=True)
        self.cash=dict.fromkeys(a.ARMS,100.)
        self.wx=dict(stamp=self.now,checked=self.now,floor=77.9,ceiling=79,
            high=dict(hist={79:39,80:61},median=80),low=dict(hist={78:100},median=78),
            outlook=dict(at=self.now,points=[[self.now+i*3600,78] for i in range(1,7)]))

    def scan(self,dt=0,hour=13):
        a.step(self.item,self.wx,True,hour,self.book,self.now+36000,self.now+dt,self.cash)
        return self.item['arena']['trades']['Live']

    def test_prospective(self):
        t=self.scan()
        self.assertEqual((t['state'],t['ticker'],t['side'],t['cost']),('pending','B','yes',.14))
        self.assertEqual(self.scan(239)['state'],'pending')
        self.assertEqual(self.scan(300)['state'],'filled')
        self.scan(600)
        self.assertAlmostEqual(self.cash['Live'],99.86)
        self.scan(35400,22)
        self.assertAlmostEqual(t['mark'][1],.095)
        with TemporaryDirectory() as d,patch.object(a.m,'ROOT',Path(d)):
            path=Path(d)/'low-001.gz'
            data={'sites':{'H_MIA':self.item}}
            a.e.a.store(path,data)
            self.assertAlmostEqual(a.balances()[True]['Live'],99.86)
            self.item['winner']='B'
            a.e.a.store(path,data)
            self.assertAlmostEqual(a.balances()[True]['Live'],100.86)
            self.assertEqual(a.balances()[False]['Live'],100)

    def test_no_chasing(self):
        self.scan()
        self.book['B'][3]=.12
        self.wx['stamp']+=300
        self.assertEqual(self.scan(300)['state'],'missed')
        self.assertEqual(len(self.item['arena']['scans']),1)
        self.assertEqual(self.cash['Live'],100)

    def test_depth(self):
        self.scan()
        self.book['B'][5]=0
        self.assertEqual(self.scan(300)['state'],'missed')

    def test_expiry(self):
        self.scan()
        self.assertEqual(self.scan(601)['state'],'expired')

    def test_stale(self):
        self.scan()
        self.wx['stamp']-=1000
        self.assertEqual(self.scan(300)['state'],'stale')

    def test_windows(self):
        self.assertFalse(a.eligible(self.item,self.wx,True,9,self.now))
        self.assertTrue(a.eligible(self.item,self.wx,False,5,self.now))
        self.assertFalse(a.possible(self.book['B'],self.wx,False))
        self.wx['outlook']['points']=[]
        self.assertFalse(a.eligible(self.item,self.wx,True,13,self.now))
