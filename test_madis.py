import gzip
import struct
import unittest
from unittest.mock import patch

import intraday
import madis


def fixture(flag=b'V',station=b'KMIA',stamp=1797874800):
    # Minimal NetCDF classic fixture with a single unlimited dimension.
    def n(i):
        return struct.pack('>I',i)
    def name(s):
        b=s.encode()
        return n(len(b))+b+b'\0'*(-len(b)%4)
    data=[('stationId',2,'',station.ljust(8,b'\0')),
          ('observationTime',6,'seconds since 1970',struct.pack('>d',stamp)),
          ('temperature',5,'kelvin',struct.pack('>f',299.15)),
          ('temperatureDD',2,'',flag+b'\0'*3),
          ('dewpoint',5,'kelvin',struct.pack('>f',288.15)),
          ('dewpointDD',2,'',b'V\0\0\0'),
          ('windSpeed',5,'meter/sec',struct.pack('>f',4.11555)),
          ('windSpeedDD',2,'',b'V\0\0\0'),
          ('skyCvr',2,'',b'FEW\0\0\0\0\0')]
    def header(start):
        out=b'CDF\1'+n(1)+n(10)+n(3)+name('recNum')+n(0)+name('len')+n(8)+name('word')+n(4)+bytes(8)+n(11)+n(len(data))
        for key,kind,unit,b in data:
            dims=n(2)+n(0)+n(1 if len(b)==8 else 2) if kind==2 else n(1)+n(0)
            attrs=n(12)+n(1)+name('units')+n(2)+name(unit) if unit else bytes(8)
            out+=name(key)+dims+attrs+n(kind)+n(len(b))+n(start)
            start+=len(b)
        return out
    return gzip.compress(header(len(header(0)))+b''.join(x[-1] for x in data))


class StationTests(unittest.TestCase):
    def test_reader(self):
        row=madis.parse(fixture(),1797872400,1797875000)[0]
        self.assertEqual(row['temp'],26)
        self.assertEqual(row['wspd'],8)
        i=intraday.estimate('MIA',[row],1797875000)
        self.assertEqual(i['max'],78.8)
        self.assertEqual(i['floor'],77.9)
        self.assertGreaterEqual(min(i['high']['hist']),78)
        self.assertLessEqual(max(i['low']['hist']),80)

    def test_rejected(self):
        for blob in [fixture(b'Q'),fixture(b'Z'),fixture(station=b'KXXX'),fixture(stamp=1797875400)]:
            self.assertFalse(madis.parse(blob,1797872400,1797875000))
        with self.assertRaises((EOFError,OSError)):
            madis.parse(fixture()[:-5],1797872400,1797875000)

    def test_rollover(self):
        with patch.object(madis,'download',side_effect=[OSError(),[dict(obsTime=1797872100,icaoId='KMIA')]]) as get:
            self.assertEqual(len(madis.collect(1797872700)),1)
            self.assertEqual(get.call_args.args[0],1797868800)

    def test_freshest_wins(self):
        row=madis.parse(fixture(),1797872400,1797875000)[0]
        later=dict(row,source='METAR',obsTime=1797874950,temp=25.1)
        i=intraday.estimate('MIA',[later,row],1797875000)
        self.assertEqual(i['stamp'],later['obsTime'])
        self.assertEqual(i['max'],78.8)
