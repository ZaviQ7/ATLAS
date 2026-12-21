"""Prospective paired paper experiment. No exchange write endpoints."""
import fcntl
import gzip
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import intraday as v
import miami as m
import engine as e

ARMS=('Frozen','Live','Guided')
START=100.0
LIMIT=26*1024


def fresh(wx,now):
    return (not wx.get('error') and 0<=now-wx.get('stamp',0)<=1200
            and 0<=now-wx.get('checked',0)<=900)


def models(item,wx,high,now):
    """Guided is a separate experiment, not a fitted probability model."""
    if not fresh(wx,now):
        return None
    h=wx.get('outlook',{})
    hours=[p[1] for p in h.get('points',[]) if now<p[0]<=now+21600]
    if len(hours)<4 or not 0<=now-h.get('at',0)<=5400:
        return None
    live=wx['high' if high else 'low']
    hist={int(k):n for k,n in live['hist'].items()}
    limit=v.integer(wx['floor' if high else 'ceiling'])
    extreme=max if high else min
    anchor=extreme(limit,v.integer(extreme(hours)))
    shift=anchor-live['median']
    out={}
    for name,quote in item['quotes'].items():
        lo,hi=quote[:2]
        p=sum(n for t,n in hist.items() if lo<=t<=hi)/100
        g=sum(n for t,n in hist.items() if lo<=extreme(limit,t+shift)<=hi)/100
        out[name]=[item['probs'][name],p,(p+g)/2]
    if any(abs(sum(row[j] for row in out.values())-1)>1e-6 for j in range(3)):
        return None
    return out,anchor


def possible(q,wx,high):
    return q[1]>=v.integer(wx['floor']) if high else q[0]<=v.integer(wx['ceiling'])


def snapshot(item):
    rows=m.markets(item['event'])
    quotes={}
    closes=[]
    for row in rows:
        k=row['ticker']
        if row['status']!='active' or k not in item['quotes']:
            raise ValueError('Market changed')
        bounds=list(e.a.bounds(row))
        if bounds!=list(item['quotes'][k][:2]):
            raise ValueError('Bracket changed')
        q=[float(row[f]) for f in ('yes_bid_dollars','yes_ask_dollars','yes_bid_size_fp','yes_ask_size_fp')]
        if not all(map(math.isfinite,q)) or not 0<=q[0]<=q[1]<=1 or min(q[2:])<0:
            raise ValueError('Invalid book')
        quotes[k]=bounds+q
        closes.append(int(datetime.fromisoformat(row['close_time'].replace('Z','+00:00')).timestamp()))
    if quotes.keys()!=item['quotes'].keys() or len(set(closes))!=1:
        raise ValueError('Incomplete book')
    return quotes,closes[0],int(time.time())


def eligible(item,wx,high,hour,now):
    if item.get('winner') or now<item['captured']:
        return False
    run=item.get('arena',{})
    if any(t['state']=='pending' and now-t['at']>=240 for t in run.get('trades',{}).values()):
        return True
    if any(t['state']=='filled' for t in run.get('trades',{}).values()) and 0<run.get('close',0)-now<=1800:
        return True
    return ((10<=hour<18 if high else 1<=hour<9)
            and (str(hour) not in run.get('scans',{}) or wx.get('stamp',0)>run.get('last',{}).get('stamp',0))
            and models(item,wx,high,now) is not None)


def step(item,wx,high,hour,book,close,now,cash):
    run=item.setdefault('arena',dict(trades={},scans={}))
    run['close']=close
    run.pop('error',None)
    trades=run['trades']
    for arm,t in trades.items():
        q=book[t['ticker']]
        if t['state']=='filled' and 0<close-now<=1800:
            if 0<q[2]<q[3]<1 and q[3]-q[2]<=.100001 and min(q[4:])>=1:
                mid=(q[2]+q[3])/2
                t['mark']=[now,mid if t['side']=='yes' else 1-mid]
        if t['state']!='pending' or now-t['at']<240:
            continue
        cost=e.a.price(q,t['side'])
        t['check']=[now,q[2:]]
        if now>=close or now-t['at']>600:
            t['state']='expired'
        elif not fresh(wx,now):
            t['state']='stale'
        elif not possible(q,wx,high):
            t['state']='excluded'
        elif cost is None or cost>t['cost']:
            t['state']='missed'
        elif cash[arm]<t['cost']:
            t['state']='cash limit'
        else:
            t['state']='filled'
            cash[arm]-=t['cost']
    if not (10<=hour<18 if high else 1<=hour<9) or close-now<=600:
        return
    if str(hour) in run['scans'] and wx.get('stamp',0)<=run.get('last',{}).get('stamp',0):
        return
    result=models(item,wx,high,now)
    if not result:
        return
    probs,anchor=result
    tickers=sorted(book)
    # Store just one shared book per city/event/hour. Rows follow sorted tickers.
    run['last']=dict(at=now,stamp=wx['stamp'],guide=anchor,guideAt=wx['outlook']['at'],
        rows=[[*book[k][2:],*[round(x,6) for x in probs[k]]] for k in tickers])
    run['scans'].setdefault(str(hour),run['last'])
    for j,arm in enumerate(ARMS):
        if trades.get(arm,{}).get('state') in ('pending','filled'):
            continue
        if trades.get(arm,{}).get('hour')==hour:
            continue
        options=[]
        for k in tickers:
            q=book[k]
            if not possible(q,wx,high):
                continue
            for side,p in [('yes',probs[k][j]),('no',1-probs[k][j])]:
                cost=e.a.price(q,side)
                if cost and .05<=p<=.95 and p-cost>=.08-1e-9 and cash[arm]>=cost:
                    options.append((p-cost,k,side,cost,p))
        if options:
            edge,k,side,cost,p=max(options)
            trades[arm]=dict(state='pending',ticker=k,side=side,cost=cost,at=now,p=p,edge=edge,hour=hour,quote=book[k][2:])


def balances():
    cash={h:{arm:START for arm in ARMS} for h in (True,False)}
    for path in m.ROOT.glob('low-???.gz'):
        for key,item in m.load(path)['sites'].items():
            for arm,t in item.get('arena',{}).get('trades',{}).items():
                if t['state']=='filled':
                    win='winner' in item and ((item['winner']==t['ticker'])==(t['side']=='yes'))
                    cash[key.startswith('H_')][arm]+=int(win)-t['cost']
    return cash


def collect():
    m.room()
    with (m.ROOT/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        now=int(time.time())
        records,work={},[]
        for key in e.KEYS:
            high=key.startswith('H_')
            city=key.split('_')[-1]
            local=v.local(now,city)
            path=m.ROOT/f'low-{local.date().toordinal()%120:03}.gz'
            if not path.exists():
                continue
            if path not in records:
                records[path]=m.load(path)
            record=records[path]
            item=record['sites'].get(key)
            wx=record.get('intraday',{}).get(city,{})
            if record['day']==str(local.date()) and item and eligible(item,wx,high,local.hour,now):
                work.append((path,item,wx,city,high))
        if not work:
            return
        cash=balances()
        dirty=set()
        with ThreadPoolExecutor(3) as pool:
            tasks=[pool.submit(snapshot,x[1]) for x in work]
            for (path,item,wx,city,high),task in zip(work,tasks):
                try:
                    book,close,at=task.result()
                    local=v.local(at,city)
                    if records[path]['day']!=str(local.date()):
                        continue
                    step(item,wx,high,local.hour,book,close,at,cash[high])
                except (OSError,ValueError,KeyError,TypeError) as exc:
                    run=item.setdefault('arena',dict(trades={},scans={}))
                    run['error']=type(exc).__name__
                    for trade in run['trades'].values():
                        if trade['state']=='pending' and now-trade['at']>600:
                            trade['state']='expired'
                dirty.add(path)
        for path in dirty:
            record=records[path]
            size=len(gzip.compress(json.dumps(record,separators=(',',':')).encode(),1))
            if size<=LIMIT:
                e.a.store(path,record)
            else:
                print('Arena paused at storage reserve',flush=True)


if __name__=='__main__':
    try:
        v.refresh()
    finally:
        try:
            m.collect()
        finally:
            try:
                e.collect_models()
            finally:
                collect()
