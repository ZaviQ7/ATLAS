"""ATLAS v4. METAR-conditioned estimates, never official settlement values."""
import fcntl
import json
import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import engine as e
import miami as m

MODELS = {k:json.loads(Path(__file__).with_name('live_'+k+'.json').read_text())
          for k in ('high','low')}
URL = e.WX.replace('hours=11','hours=27')


def local(now,city):
    return datetime.fromtimestamp(now,timezone.utc)-timedelta(hours=e.a.SITES[city][1])


def integer(f):
    return math.floor(f+.5)


def forecast(city,day,hour,obs,trend,bound,kind):
    sign = 1 if kind=='high' else -1
    model = MODELS[kind]
    lat,lon,bands = model['sites'][city]
    angle = day.timetuple().tm_yday*.0172
    clouds = obs.get('clouds') or [{}]
    cover = clouds[0].get('cover') or obs.get('cover')
    cloud = {'CLR':0,'SKC':0,'FEW':1,'SCT':2,'BKN':3,'OVC':4}.get(cover,2)
    temp = 32+obs['temp']*1.8
    x = [hour,temp,1.8*(obs['temp']-obs['dewp']),float(obs['wspd']),cloud,trend,
         math.sin(angle),math.cos(angle),lat,lon,sign*(bound-temp)]
    if not all(math.isfinite(v) for v in x):
        raise ValueError('Invalid weather features')
    remaining = model['base']
    for node in model['trees']:
        while isinstance(node,list):
            node = node[2 if x[node[0]]<=node[1] else 3]
        remaining += node
    # Each possible final outcome must respect the observed station extreme.
    vals = sorted(integer(bound+sign*max(0,remaining+err)) for err in bands[hour//4])
    return dict(median=vals[len(vals)//2],hist={v:vals.count(v) for v in set(vals)})


def estimate(city,weather,now,prior=None):
    day = local(now,city).date()
    station = e.a.SITES[city][0]
    reports = {}
    for obs in weather:
        if obs.get('icaoId')!=station or obs.get('obsTime',now+1)>now:
            continue
        if local(obs['obsTime'],city).date()!=day:
            continue
        if isinstance(obs.get('temp'),(int,float)) and -60<=obs['temp']<=60:
            reports[obs['obsTime']]=obs
    if not reports:
        raise ValueError('No same-day readings')
    stamp = max(reports)
    latest = reports[stamp]
    hour = local(stamp,city).hour
    temps = {s:round(32+1.8*w['temp'],3) for s,w in sorted(reports.items())}
    hourly = {local(s,city).hour:t for s,t in temps.items()}
    high,low = max(temps.values()),min(temps.values())
    # HF METAR temperatures are whole Celsius. Allow half a degree in
    # either direction before enforcing a Fahrenheit settlement constraint.
    def margin(s):
        return .9 if reports[s].get('source')=='NOAA MADIS' else 0
    floor=max(t-margin(s) for s,t in temps.items())
    ceiling=min(t+margin(s) for s,t in temps.items())
    if prior and "max" in prior and prior['day']==str(day):
        if stamp<prior['stamp']:
            raise ValueError('Station response is older than saved reading')
        # Retain an earlier extreme through temporary gaps in the feed.
        high,low = max(prior['max'],high),min(prior['min'],low)
        floor=max(floor,prior.get('floor',prior['max']))
        ceiling=min(ceiling,prior.get('ceiling',prior['min']))
    out = dict(day=str(day),station=station,stamp=stamp,temp=temps[stamp],max=high,min=low,
               floor=round(floor,3),ceiling=round(ceiling,3),hours=len(hourly),expected=hour+1,checked=now)
    if now-stamp>5400:
        out['error']='Reading older than 90 min'
    elif latest.get('dewp') is None or latest.get('wspd') is None:
        out['error']='Missing dew point or wind'
    else:
        trend = temps[stamp]-hourly.get(hour-1,temps[stamp])
        for kind,bound in [('high',out['floor']),('low',out['ceiling'])]:
            out[kind]=forecast(city,day,hour,latest,trend,bound,kind)
    return out


def checkpoint(record,city,item,now):
    # One prospective paired comparison per event, after the original forecast.
    hour = local(now,city).hour
    for kind,key,target in [('high','H_'+city,15),('low',city,6)]:
        original = record['sites'].get(key)
        if (not original or original.get('late') or kind not in item or hour!=target
                or 'checkpoint' in original or item['stamp']<=original['captured']):
            continue
        hist = item[kind]['hist']
        probs = {k:sum(n for t,n in hist.items() if q[0]<=int(t)<=q[1])/100
                 for k,q in original['quotes'].items()}
        if abs(sum(probs.values())-1)<1e-8:
            original['checkpoint']=dict(at=now,stamp=item['stamp'],probs=probs)


def update(weather,now,details=None,models=None):
    m.room()
    m.ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (m.ROOT/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        groups = {}
        for city in e.a.SITES:
            day=local(now,city).date()
            groups.setdefault(day,[]).append(city)
        for day,cities in groups.items():
            path=m.ROOT/f'low-{day.toordinal()%120:03}.gz'
            record=m.load(path) if path.exists() else {}
            if record.get('day')!=str(day):
                record=dict(day=str(day),sites={})
            runs=record.setdefault('intraday',{})
            for city in cities:
                try:
                    item=estimate(city,weather,now,runs.get(city))
                    if details is not None:
                        if now-item['stamp']>1200:
                            item['error']='Delayed observation (over 20 min)'
                            item.pop('high',None)
                            item.pop('low',None)
                        previous=runs.get(city,{})
                        if 'outlook' in previous:
                            item['outlook']=previous['outlook']
                    runs[city]=item
                    checkpoint(record,city,item,now)
                except (ValueError,KeyError,TypeError,IndexError) as exc:
                    item=runs.setdefault(city,dict(day=str(day),stamp=0))
                    item['error']=str(exc)[:80]
                    item['checked']=now
                if details is not None:
                    item['feeds']=details[city]
                    item['source']=next((r['source'] for r in reversed(weather)
                        if r.get('icaoId')==e.a.SITES[city][0] and r.get('obsTime')==item['stamp']),item.get('source','Unavailable'))
                    if city in models:
                        item['outlook']=models[city]
            e.a.store(path,record)


def refresh():
    import feeds
    m.room()
    now=int(time.time())
    need=False
    for c in e.a.SITES:
        day=local(now,c).date()
        path=m.ROOT/f'low-{day.toordinal()%120:03}.gz'
        row=m.load(path) if path.exists() else {}
        last=row.get('intraday',{}).get(c,{}).get('outlook',{}).get('at',0)
        if now-last>=3600:
            need=True
    weather,details,models=feeds.collect(URL,need)
    update(weather,int(time.time()),details,models)


def report():
    m.report()
    now=int(time.time())
    for city in e.a.SITES:
        day=local(now,city).date()
        path=m.ROOT/f'low-{day.toordinal()%120:03}.gz'
        r=m.load(path) if path.exists() else {}
        i=r.get('intraday',{}).get(city,{}) if r.get('day')==str(day) else {}
        if i.get('feeds'):
            print(city,'|',i.get('source'), '|', ', '.join(k+' '+str(round((now-t)/60))+'m' for k,t in i['feeds']['times'].items()))
            if city=='MIA':
                print('Feed status',i['feeds']['status'])
        if i.get('error') or not i or now-i['stamp']>1200:
            print(city,i.get('error','Waiting for fresh weather'))
        else:
            print(city,round((now-i['stamp'])/60),'min old | observed',i['min'],'to',i['max'],
                  '| live low/high',i['low']['median'],i['high']['median'],'F')


if __name__=='__main__':
    if sys.argv[1]=='collect':
        try:
            refresh()
        finally:
            try:
                m.collect()
            finally:
                e.collect_models()
    elif sys.argv[1]=='report':
        report()
    elif sys.argv[1]=='refresh':
        refresh()
