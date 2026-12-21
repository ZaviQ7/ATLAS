"""Five high and five low forecasts in the existing daily research slot."""
import json, sys, time, math, fcntl, re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
import atlas as a
import miami as m

HIGH = json.loads(Path(__file__).with_name('high_model.json').read_text())
KEYS = list(a.SITES)+['H_'+c for c in a.SITES]
WX = a.WX.replace('hours=4','hours=11')


def high_book(city,day):
    prefix = 'KXHIGHT' if city in ('ATL','PHX') else 'KXHIGH'
    name = prefix+city+'-'+m.event(day).split('-')[1]
    station = 'CLI'+a.SITES[city][0][1:]
    quotes = {}
    for row in m.markets(name):
        rule = row['rules_primary']
        if (row['status']!='active' or 'maximum temperature' not in rule
                or f'({station})' not in rule or 'The Weather Company' not in rule):
            raise ValueError('Check high contract rules')
        quotes[row['ticker']] = [*a.bounds(row),*[float(row[k]) for k in (
            'yes_bid_dollars','yes_ask_dollars','yes_bid_size_fp','yes_ask_size_fp')]]
    ranges = sorted(q[:2] for q in quotes.values())
    if (not ranges or ranges[0][0]!=-1000 or ranges[-1][1]!=1000
            or any(x[1]+1!=y[0] for x,y in zip(ranges,ranges[1:]))):
        raise ValueError('Incomplete high market')
    return name, quotes


def high_sample(city,day,weather,now):
    station,offset = a.SITES[city]
    start = datetime(day.year,day.month,day.day,tzinfo=timezone.utc).timestamp()+3600*(offset+9)
    if not start+3600<=now<start+9*3600:
        raise ValueError('Outside morning or catch-up window')
    obs = max((w for w in weather if w['icaoId']==station and start<=w['obsTime']<start+3600),
              key=lambda w:w['obsTime'],default=None)
    if not obs:
        raise ValueError('Missing 09 standard hour observation')
    # Single-threaded collector, identical tree format and feature order.
    original = a.MODEL
    try:
        a.MODEL = HIGH
        values = a.distribution(city,day,obs)
    finally:
        a.MODEL = original
    name,quotes = high_book(city,day)
    probs,signal = a.choose(quotes,values)
    captured = int(time.time())
    late = captured>=start+5400
    return dict(event=name,captured=captured,quotes=quotes,probs=probs,
                weather=[obs[k] for k in ('icaoId','obsTime','temp','dewp','wspd')],
                median=sorted(values)[len(values)//2],late=late,
                signal=None if late else signal)


def alert(item):
    conf = m.ROOT/'discord.url'
    if not conf.is_file() or 'paper' not in item:
        return
    url = conf.read_text().strip()
    if not re.fullmatch(r'https://discord.com/api/webhooks/[0-9]+/[\w.-]+',url):
        return
    k,side,cost = item['paper']
    data = json.dumps(dict(content=f'ATLAS paper entry • {k} • {side.upper()} • modeled cost ${cost:.3f}',
                           allowed_mentions={'parse':[]})).encode()
    try:
        with urlopen(Request(url,data,{'Content-Type':'application/json','User-Agent':'ATLAS/3'}),timeout=5):
            pass
    except Exception:
        print('Optional Discord delivery failed',file=sys.stderr)


def collect_models():
    m.room()
    with (m.ROOT/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        utc = datetime.now(timezone.utc)
        day = utc.date()
        path = m.ROOT/f'low-{day.toordinal()%120:03}.gz'
        record = m.load(path) if path.exists() else {}
        if record.get('day')!=day.isoformat():
            record = dict(day=day.isoformat(),sites={})
        weather = None
        for key in KEYS:
            high = key.startswith('H_')
            city = key.split('_')[-1]
            elapsed = (utc.hour-a.SITES[city][1])*60+utc.minute
            item = record['sites'].get(key)
            notify = False
            try:
                now = int(time.time())
                if item and item['signal'] and 'recheck' not in item and 240<=now-item['captured']<=600:
                    quotes = (high_book if high else a.book)(city,day)[1]
                    a.confirm(item,quotes,int(time.time()))
                    # When v5 diagnostics exist, never confirm against a stale or
                    # already excluded bracket. Preserve the original forecast.
                    wx=record.get('intraday',{}).get(city,{})
                    if 'paper' in item and (m.ROOT/'feeds.py').is_file():
                        ticker=item['paper'][0]
                        lo,hi=quotes[ticker][:2]
                        if not wx.get('feeds') or wx.get('error') or not 0<=time.time()-wx.get('stamp',0)<=1200:
                            item['blocked']='stale observation'
                        elif (high and math.floor(wx.get('floor',wx['max'])+.5)>hi) or (not high and math.floor(wx.get('ceiling',wx['min'])+.5)<lo):
                            item['blocked']='bracket outside observed range'
                        if item.get('blocked'):
                            item.pop('paper')
                    notify = 'paper' in item
                elif not item and (600<=elapsed<1080 if high else 60<=elapsed<90):
                    if weather is None:
                        weather = m.get(WX)
                    sample = high_sample if high else a.sample
                    record['sites'][key] = sample(city,day,weather,now)
                else:
                    continue
                record.pop(key,None)
            except Exception as exc:
                record[key] = str(exc)[:120]
            a.store(path,record)
            if notify:
                alert(item)
        a.settle_one(int(time.time()))


if __name__=='__main__':
    if sys.argv[1]=='collect':
        try:
            m.collect()
        finally:
            collect_models()
    elif sys.argv[1]=='report':
        a.report()
        rows = [m.load(p) for p in m.ROOT.glob('low-???.gz')]
        print('ATLAS v3 | highs | late forecasts are observation only')
        for c in a.SITES:
            items = [r['sites']['H_'+c] for r in rows if 'H_'+c in r['sites']]
            if items:
                i=max(items,key=lambda x:x['captured'])
                print(i['event'], i['median'],'F median', 'late' if i['late'] else 'on time',len(items),'forecasts')
            else:
                print(c,'waiting')
