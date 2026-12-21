import unittest
from datetime import date,datetime,timezone
from unittest.mock import patch
import engine as e

class HighTests(unittest.TestCase):
    def test_window(self):
        day=date(2026,12,21)
        start=int(datetime(2026,12,21,14,53,tzinfo=timezone.utc).timestamp())
        w=[dict(icaoId='KMIA',temp=23,dewp=19,wspd=4,obsTime=start)]
        with patch.object(e,'high_book',return_value=('demo',{'A':[-1000,75,.1,.11,1,1],'B':[76,1000,.89,.90,1,1]})):
            for dt in [600,9000]:
                with patch('time.time',return_value=start+dt):
                    r=e.high_sample('MIA',day,w,start+dt)
                    self.assertAlmostEqual(sum(r['probs'].values()),1)
                    self.assertEqual(r['late'],dt==9000)
                    if r['late']:
                        self.assertIsNone(r['signal'])
            with self.assertRaises(ValueError):
                e.high_sample('MIA',day,w,start-100)
    def test_guard(self):
        with patch.object(e.m,'markets',return_value=[dict(status='active',rules_primary='maximum temperature (CLIATL) The Weather Company')]):
            with self.assertRaises(ValueError):
                e.high_book('MIA',date.today())
