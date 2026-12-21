import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import intraday as v

NOW=int(datetime(2026,12,21,20,10,tzinfo=timezone.utc).timestamp())

def obs(f,at=NOW):
    return dict(icaoId='KMIA',obsTime=at,temp=(f-32)/1.8,dewp=17,wspd=6,cover='FEW')


class Live(unittest.TestCase):
    def test_78_and_61(self):
        item=v.estimate('MIA',[obs(61,NOW-7200),obs(78,NOW-3600),obs(74)],NOW)
        self.assertGreaterEqual(min(item['high']['hist']),78)
        self.assertLessEqual(max(item['low']['hist']),61)
        for key in ('high','low'):
            self.assertEqual(sum(item[key]['hist'].values()),100)
            self.assertTrue(35<item[key]['median']<100)
        later=v.estimate('MIA',[obs(72,NOW+300)],NOW+300,item)
        self.assertEqual((later['max'],later['min']),(78,61))

    def test_standard_midnight(self):
        t=int(datetime(2026,7,1,5,10,tzinfo=timezone.utc).timestamp())
        i=v.estimate('MIA',[obs(89,t-700),obs(74,t),obs(92,t+1)],t)
        self.assertEqual((i['min'],i['max']),(74,74))
        self.assertEqual(v.local(t,'PHX').day,30)

    def test_missing(self):
        stale=v.estimate('MIA',[obs(78,NOW-6000)],NOW)
        self.assertNotIn('high',stale)
        with self.assertRaises(ValueError):
            v.estimate('PHX',[obs(78)],NOW)
        self.assertNotIn('low',v.estimate('MIA',[dict(obs(74),dewp=None)],NOW))

    def test_original_and_storage(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(v.m,'ROOT',Path(tmp)):
            day=v.local(NOW,'MIA').date()
            path=Path(tmp)/f'low-{day.toordinal()%120:03}.gz'
            i=dict(captured=NOW-7200,probs={'A':.42,'B':.58},quotes={'A':[-1000,77],'B':[78,1000]})
            v.e.a.store(path,dict(day=str(day),sites={'H_MIA':i}))
            v.update([obs(78)],NOW)
            v.update([obs(80,NOW+300)],NOW+300)
            rec=v.m.load(path)
            j=rec['sites']['H_MIA']
            self.assertEqual(j['probs'],i['probs'])
            self.assertEqual(j['checkpoint']['probs'],{'A':0,'B':1})
            self.assertEqual(j['checkpoint']['at'],NOW)
            self.assertEqual(rec['intraday']['MIA']['max'],80)
            self.assertLess(path.stat().st_size,32768)
