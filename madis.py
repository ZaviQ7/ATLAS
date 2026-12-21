"""Streaming reader for NOAA MADIS high-frequency airport observations."""
import gzip
import io
import struct
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen

BASE='https://madis-data.ncep.noaa.gov/madisPublic/data/LDAD/hfmetar/netCDF/'
NAME='NOAA MADIS'
TARGETS={s.encode():s for s in ('KMIA','KATL','KPHL','KAUS','KPHX')}
MAX_BYTES=4*1024*1024


def header(stream):
    """Read classic NetCDF metadata, locating interleaved record variables by name."""
    def take(n):
        if n>262144 or stream.tell()+n>1048576:
            raise ValueError('Large header')
        data=stream.read(n)
        if len(data)!=n:
            raise EOFError('Incomplete header')
        return data

    def number():
        return struct.unpack('>I',take(4))[0]

    def padded(n):
        return take((n+3)//4*4)[:n]

    def name():
        return padded(number()).decode('ascii')

    def count(tag):
        actual,n=number(),number()
        if (actual!=tag and (actual,n)!=(0,0)) or n>4096:
            raise ValueError('Bad NetCDF list')
        return range(n)

    def attributes():
        units=b''
        for _ in count(12):
            key,kind,n=name(),number(),number()
            value=padded(n*{1:1,2:1,3:2,4:4,5:4,6:8}[kind])
            if key=='units':
                units=value.rstrip(b'\0')
        return units

    if take(4)!=b'CDF\x01':
        raise ValueError('Unsupported NOAA format')
    n=number()
    dims=[(name(),number()) for _ in count(10)]
    attributes()
    fields={}
    for _ in count(11):
        key=name()
        rank=number()
        if rank>16:
            raise ValueError('Invalid rank')
        ids=[number() for _ in range(rank)]
        units=attributes()
        kind,size,start=number(),number(),number()
        if ids and dims[ids[0]][1]==0:
            fields[key]=(kind,size,start,units)
    first=min(x[2] for x in fields.values())
    stride=sum(x[1] for x in fields.values())
    if not (0<n<=50000 and 0<stride<=8192 and 0<=first-stream.tell()<=1048576
            and first+n*stride<=48*1024**2):
        raise ValueError('Unexpected record layout')
    offsets={}
    for key,kind,width in [('stationId',2,6),('observationTime',6,8),('temperature',5,4),
                           ('temperatureDD',2,1),('dewpoint',5,4),('dewpointDD',2,1),
                           ('windSpeed',5,4),('windSpeedDD',2,1),('skyCvr',2,8)]:
        actual,size,pos,units=fields[key]
        if kind!=actual or width>size or not 0<=pos-first<=stride-size:
            raise ValueError('Unexpected field '+key)
        offsets[key]=pos-first
    for key,unit in [('temperature',b'kelvin'),('dewpoint',b'kelvin'),
                     ('windSpeed',b'meter/sec'),('observationTime',b'seconds since 1970')]:
        if not fields[key][3].startswith(unit):
            raise ValueError('Unexpected units')
    stream.seek(first)
    return n,stride,offsets


def parse(blob,hour,now):
    result={}
    with gzip.GzipFile(fileobj=io.BytesIO(blob)) as stream:
        n,stride,off=header(stream)
        pos=off['stationId']
        for _ in range(n):
            record=stream.read(stride)
            if len(record)!=stride:
                raise EOFError('Short NOAA record')
            station=TARGETS.get(record[pos:pos+6].rstrip(b'\0 '))
            if not station:
                continue
            ts=struct.unpack_from('>d',record,off['observationTime'])[0]
            if not (hour<=ts<hour+3600 and ts<=now and ts%300==0):
                continue
            def measure(key):
                if record[off[key+'DD']] not in b'VCG':
                    return None
                return struct.unpack_from('>f',record,off[key])[0]
            k=measure('temperature')
            if k is None or not 220<=k<=330:
                continue
            dew=measure('dewpoint')
            wind=measure('windSpeed')
            cover=record[off['skyCvr']:off['skyCvr']+8].rstrip(b'\0 ').decode('ascii','ignore')
            result[station,ts]=dict(source=NAME,icaoId=station,obsTime=int(ts),
                temp=round(k-273.15,2),dewp=round(dew-273.15,2) if dew and 180<=dew<=330 else None,
                wspd=round(wind*1.943844,2) if wind is not None and 0<=wind<=90 else None,
                cover=cover or None)
        if stream.read(1):
            raise ValueError('Unexpected trailing data')
    return list(result.values())


def download(hour,now):
    path=datetime.fromtimestamp(hour,timezone.utc).strftime('%Y%m%d_%H00.gz')
    with urlopen(Request(BASE+path,headers={'User-Agent':'ATLAS-Pi/6 weather research'}),timeout=15) as response:
        blob=response.read(MAX_BYTES+1)
    if len(blob)>MAX_BYTES:
        raise ValueError('Large compressed file')
    return parse(blob,hour,now)


def collect(now=None):
    now=int(time.time()) if now is None else now
    hour=now//3600*3600
    rows=[]
    errors=[]
    # During rollover the newest published observations often belong to last hour.
    for h in ([hour-3600] if now-hour<120 else [hour,hour-3600]):
        try:
            rows.extend(download(h,now))
        except (OSError,ValueError,KeyError,IndexError,EOFError) as exc:
            errors.append(exc)
        if len({r['icaoId'] for r in rows if now-r['obsTime']<=1200})==len(TARGETS):
            break
        if now-hour>=1200:
            break
    if not rows and errors:
        raise errors[0]
    return rows


if __name__=='__main__':
    rows=collect()
    for station in sorted(TARGETS.values()):
        samples=sorted((r for r in rows if r['icaoId']==station),key=lambda r:r['obsTime'])
        if not samples:
            print(station,'no valid reports')
            continue
        last=samples[-1]
        age=(time.time()-last['obsTime'])/60
        print(station,len(samples),'reports',time.strftime('%H:%M UTC',time.gmtime(last['obsTime'])),
              '%.1f min old'%age,'%.1f F'%(last['temp']*1.8+32))
