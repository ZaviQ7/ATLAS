"""Local diagnostics. Never print raw errors, request URLs, tokens or headers."""
import sqlite3, re, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import feeds

def classify(text):
    for label,pat in [
        ('rate limit / quota',r'429|quota|rate limit|too many requests|usage limit'),
        ('access / token',r'401|403|forbidden|unauthorized|invalid token|token.*(expired|missing|invalid)|authentication|permission denied'),
        ('TLS certificate date',r'certificate.*(expired|not yet valid)'),
        ('TLS trust or certificate',r'certificate|ssl|tls'),
        ('DNS lookup',r'name resolution|getaddrinfo|name or service|nodename|gaierror'),
        ('connection refused',r'connection refused|errno 111'),
        ('no network route',r'unreachable|no route'),
        ('timeout',r'timed? ?out|timeout'),
        ('connection interrupted',r'reset by peer|remote end|disconnected|broken pipe'),
        ('server error',r'\b50[0234]\b|bad gateway|service unavailable'),
        ('response format',r'json|expecting value|decode|keyerror|no data'),
        ('local storage',r'locked|disk|no space|readonly')]:
        if re.search(pat,str(text),re.I):
            return label
    return 'unclassified' if text else 'no error text'

def inspect(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        db.execute('pragma query_only=on')
        db.execute('pragma temp_store=memory')
        rows=db.execute('select response_code, error, response_message, update_count from api_polls order by id desc limit 20').fetchall()
        print('Last 20 polls',dict(Counter((int(c) if str(c).isdigit() else '-',classify(e or msg)) for c,e,msg,_ in rows)))
        for label,sql in [('Last poll with updates','select completed_at from api_polls where update_count>0 order by id desc limit 1'),('Last station reading','select max(observed_at) from observation_updates')]:
            r=db.execute(sql).fetchone()
            print(label,datetime.fromtimestamp(feeds.stamp(r[0]),timezone.utc).isoformat() if r and r[0] else 'none')
        print('DB size MiB',round(path.stat().st_size/1048576,1))

def probe(pair):
    label,url=pair
    try:
        if label=='IEM':
            records=feeds.iem(feeds.fetch(url))
            age=round((time.time()-max(r['obsTime'] for r in records))/60)
            return label+' newest reading '+str(age)+' min old'
        with urlopen(Request(url,headers={'User-Agent':'ATLAS-Pi/5 diagnostics'}),timeout=12) as res:
            return label+' reachable HTTP '+str(res.status)
    except HTTPError as exc:
        return label+' reachable HTTP '+str(exc.code)
    except Exception as exc:
        return label+' '+type(exc).__name__+' / '+classify(exc)

if __name__=='__main__':
    print('Pi UTC',datetime.now(timezone.utc).isoformat())
    try:
        inspect(feeds.DB)
    except Exception as exc:
        print('Listener DB',type(exc).__name__,classify(exc))
    print('Direct token configured', (feeds.a.m.ROOT/'synoptic.token').is_file())
    print('Public connectivity checks, no account credentials sent')
    with ThreadPoolExecutor(3) as pool:
        for line in pool.map(probe,[('IEM',feeds.IEM),('Synoptic (unauthenticated)','https://api.synopticdata.com/v2/stations/timeseries?stid=KMIA&recent=10'),('METAR','https://aviationweather.gov/api/data/metar?ids=KMIA&format=json')]):
            print(line)
