import sqlite3,tempfile,unittest,time
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
import feeds as f
import intraday as v

NOW=1797874800
def iso(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()

class FeedTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        patcher=patch.object(v.m,'ROOT',self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_database(self):
        p=self.root/'synoptic.sqlite3'
        db=sqlite3.connect(p)
        db.executescript('CREATE TABLE observation_updates(id INTEGER PRIMARY KEY,station,observed_at,air_temp_f,dew_point_f,wind_speed_mph); CREATE TABLE api_polls(id INTEGER PRIMARY KEY,completed_at,response_code,error);')
        db.execute('INSERT INTO api_polls VALUES(1,?,200,NULL)',(iso(NOW),))
        for at in [NOW-90,NOW-200000]:
            db.execute("INSERT INTO observation_updates VALUES(NULL,'KMIA',?,78,67,11.5077945)",(iso(at),))
        db.commit()
        db.close()
        before=p.read_bytes()
        rows,status=f.synoptic(NOW,p)
        self.assertEqual(p.read_bytes(),before)
        self.assertEqual(len(rows),1)
        self.assertAlmostEqual(rows[0]['wspd'],10)
        self.assertIn('last OK',status)

    def test_direct(self):
        r=f.direct(dict(UNITS={'air_temp':'Celsius'},STATION=[dict(STID='KMIA',OBSERVATIONS=dict(date_time=[iso(NOW)],air_temp_set_1=[24]))]))
        self.assertEqual(r[0]['temp'],24)
        self.assertRaises(ValueError,f.direct,{'UNITS':{'air_temp':'F'}})

    def test_fallback(self):
        s='station,valid,tmpf,dwpf,sknt,skyc1\nMIA,2026-12-21 17:35,78,65,5,FEW'
        rows=f.iem(s)
        old=f.reading('METAR','KMIA',iso(NOW-2600),76,65,5)
        with patch.object(f.madis,'collect',return_value=[]),patch.object(f,'fetch',side_effect=lambda url:s if url==f.IEM else f.json.dumps([old])),patch.object(f,'DB',self.root/'none'),patch.object(f.time,'time',return_value=NOW):
            weather,details,models=f.collect('metar',False)
        self.assertEqual(v.estimate('MIA',weather,NOW)['temp'],78)
        v.update(weather,NOW,details,models)
        path=next(self.root.glob('low-*.gz'))
        i=v.m.load(path)['intraday']['MIA']
        self.assertEqual(i['source'],'IEM ASOS')
        v.update(weather,NOW+1600,details,models)
        stale=v.m.load(path)['intraday']['MIA']
        self.assertNotIn('high',stale)
        self.assertIn('Delayed',stale['error'])

    def test_outlook(self):
        h=dict(time=[NOW-60,NOW+3600],temperature_2m=[70,78],cloud_cover=[20,30],shortwave_radiation=[100,125])
        r=dict(latitude=25.79,longitude=-80.32,hourly_units={'temperature_2m':'°F'},hourly=h)
        result=f.guidance([r],NOW)
        self.assertEqual(len(result['MIA']['points']),1)
        self.assertFalse(f.guidance([dict(r,latitude=35)],NOW))
