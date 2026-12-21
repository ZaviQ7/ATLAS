"""Optional read-only station inputs. Never reads the listener configuration."""
import csv,io,json,math,sqlite3,time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from urllib.request import Request,urlopen
import atlas as a
import madis

DB=Path.home()/'synoptic_weather_listener/data/synoptic.sqlite3'
STATIONS=[s for s,_ in a.SITES.values()]
IEM=('https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?'+
     '&'.join('station='+s[1:] for s in STATIONS)+
     '&data=tmpf&data=dwpf&data=sknt&data=skyc1&hours=24&tz=Etc%2FUTC&format=onlycomma&report_type=1')
OUTLOOK=('https://api.open-meteo.com/v1/forecast?latitude=25.79,33.64,39.87,30.19,33.43'
         '&longitude=-80.32,-84.43,-75.24,-97.67,-112.01&hourly=temperature_2m,cloud_cover,shortwave_radiation'
         '&models=gfs_hrrr&temperature_unit=fahrenheit&forecast_days=2&timeformat=unixtime')
ORDER=['MIA','ATL','PHIL','AUS','PHX']


def fetch(url):
    with urlopen(Request(url,headers={'User-Agent':'ATLAS-Pi/5 personal weather research'}),timeout=12) as r:
        return r.read(1048576).decode()


def stamp(t):
    d=datetime.fromisoformat(t.replace('Z','+00:00'))
    return int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())


def reading(name,station,t,f,dew,wind,cover=None):
    if station not in STATIONS or not -60<=float(f)<=135:
        raise ValueError('Invalid station or temperature')
    def number(v,lo,hi):
        try:
            return float(v) if lo<=float(v)<=hi else None
        except (ValueError,TypeError):
            return None
    d=number(dew,-100,110)
    return dict(source=name,icaoId=station,obsTime=stamp(t),temp=(float(f)-32)/1.8,
                dewp=None if d is None else (d-32)/1.8,wspd=number(wind,0,170),cover=cover)


def synoptic(now,path=None):
    dbpath=path or DB
    if not dbpath.is_file():
        return [],'No local database'
    cutoff=datetime.fromtimestamp(now-86400,timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')
    with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        db.execute('pragma query_only=on')
        db.execute('pragma temp_store=memory')
        db.execute('pragma cache_size=-1024')
        deadline=time.monotonic()+3
        db.set_progress_handler(lambda:int(time.monotonic()>deadline),10000)
        rows=[]
        for s,t,f,d,w in db.execute("""SELECT station,observed_at,air_temp_f,dew_point_f,wind_speed_mph
            FROM observation_updates WHERE observed_at>=? AND station IN (?,?,?,?,?)
            ORDER BY id DESC LIMIT 9000""",(cutoff,*STATIONS)):
            try:
                rows.append(reading('Synoptic',s,t,f,d,None if w is None else w/1.15077945))
            except (ValueError,TypeError,AttributeError):
                continue
        info='Local DB'
        try:
            latest=db.execute('select completed_at,response_code from api_polls order by id desc limit 1').fetchone()
            ok=db.execute("select completed_at from api_polls where response_code=200 and (error is null or error='') order by id desc limit 1").fetchone()
            if latest:
                info+=f' · last poll {str(latest[0])[:19]} HTTP {latest[1]}'
            if ok:
                info+=' · last OK '+str(ok[0])[:19]
            if not rows:
                info+=' · no recent target readings'
        except sqlite3.Error:
            info+=' · poll history unavailable'
    return rows,info


def iem(text):
    rows=[]
    for r in csv.DictReader(io.StringIO(text)):
        try:
            rows.append(reading('IEM ASOS','K'+r['station'],r['valid'],r['tmpf'],r.get('dwpf'),r.get('sknt'),r.get('skyc1')))
        except (ValueError,TypeError,KeyError,AttributeError):
            continue
    if not rows:
        raise ValueError('No station reports')
    return rows


def guidance(payload,now):
    result={}
    for c,row in zip(ORDER,payload):
        lat,lon,_=a.MODEL['sites'][c]
        if abs(lat-row['latitude'])>.16 or abs(lon-row['longitude'])>.16 or row['hourly_units']['temperature_2m']!='°F':
            continue
        h=row['hourly']
        points=[[t,v,cl,rad] for t,v,cl,rad in zip(h['time'],h['temperature_2m'],h['cloud_cover'],h['shortwave_radiation'])
                if now<t<=now+6*3600 and all(isinstance(x,(float,int)) and math.isfinite(x) for x in (v,cl,rad))]
        if points:
            result[c]=dict(at=now,points=points)
    return result


def collect(url,need_model):
    now=int(time.time())
    status={}
    try:
        local,status['Synoptic']=synoptic(now)
    except (sqlite3.Error,OSError) as exc:
        local,status['Synoptic']=[],type(exc).__name__
    jobs={'METAR':lambda:json.loads(fetch(url)),madis.NAME:madis.collect}
    if any(not any(r['icaoId']==s and 0<=now-r['obsTime']<=600 for r in local) for s in STATIONS):
        if (a.m.ROOT/'synoptic.token').is_file():
            jobs['Synoptic API']=request_direct
    if need_model:
        jobs['HRRR']=lambda:guidance(json.loads(fetch(OUTLOOK)),now)
    output={}
    with ThreadPoolExecutor(4) as pool:
        pending={k:pool.submit(fn) for k,fn in jobs.items()}
        for k,job in pending.items():
            try:
                output[k]=job.result()
                status[k]='OK' if output[k] else 'Empty'
            except Exception as exc:
                status[k]=type(exc).__name__+str(getattr(exc,"code",""))
    now=int(time.time())
    metars=output.get('METAR',[])
    for r in metars:
        r['source']='METAR'
    # Try the slower archive only if a station lacks fresh coverage.
    candidates=output.get(madis.NAME,[])+output.get('Synoptic API',[])+local+metars
    if any(not any(r.get('icaoId')==s and r.get('temp') is not None and
                   0<=now-r['obsTime']<=1200 for r in candidates) for s in STATIONS):
        try:
            output['IEM ASOS']=iem(fetch(IEM))
            status['IEM ASOS']='OK'
        except Exception as exc:
            status['IEM ASOS']=type(exc).__name__
    # A routine METAR wins timestamp ties over lower-precision reports.
    rows=output.get('IEM ASOS',[])+output.get('Synoptic API',[])+local+output.get(madis.NAME,[])+metars
    details={}
    for c,(s,_) in a.SITES.items():
        recent=[r for r in rows if r['icaoId']==s and 0<=now-r['obsTime']<=86400 and r.get('temp') is not None]
        recent.sort(key=lambda r:r['obsTime'])
        times={r['source']:r['obsTime'] for r in recent}
        details[c]=dict(times=times,status=status)
        for r in recent:
            if r['source']=='METAR':
                continue
            prev=next((x for x in reversed(recent) if x['source']=='METAR' and 0<=r['obsTime']-x['obsTime']<=4500),None)
            if prev:
                for k in ('dewp','wspd','clouds','cover'):
                    if k=='clouds' and r.get('cover'):
                        continue
                    if r.get(k) is None:
                        r[k]=prev.get(k)
    return rows,details,output.get('HRRR',{})


def direct(payload):
    units=payload.get('UNITS',{})
    if units.get('air_temp') not in ('C','Celsius','degC'):
        raise ValueError('Unexpected API units or credentials')
    rows=[]
    for site in payload['STATION']:
        o=site['OBSERVATIONS']
        for t,temp in zip(o.get('date_time',[]),o.get('air_temp_set_1',[])):
            if isinstance(temp,(int,float)) and -50<=temp<=55:
                rows.append(reading('Synoptic API',site['STID'],t,temp*1.8+32,None,None))
    return rows


def request_direct():
    from urllib.parse import urlencode
    token=(a.m.ROOT/'synoptic.token').read_text().strip()
    args=dict(stid=','.join(STATIONS),recent=45,units='metric',hfmetars=1,vars='air_temp',token=token)
    return direct(json.loads(fetch('https://api.synopticdata.com/v2/stations/timeseries?'+urlencode(args))))


if __name__=='__main__':
    try:
        rows,info=synoptic(int(time.time()))
        print('Synoptic',info)
        for station in STATIONS:
            at=max((r['obsTime'] for r in rows if r['icaoId']==station),default=None)
            print(station, str(round((time.time()-at)/60))+' min old' if at else 'no local reading in last 24 hours')
    except (sqlite3.Error,OSError) as exc:
        print('Local Synoptic unavailable',type(exc).__name__)
