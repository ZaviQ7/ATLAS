"""Test a Synoptic public weather token before enabling the v5 direct feed."""
import getpass
import json
import os
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
import feeds


def explain(payload):
    # Never print raw error bodies, which may echo credentials.
    msg=str(payload.get('SUMMARY',{}).get('RESPONSE_MESSAGE','')).lower()
    for words,reason in [
        (('invalid token',),'Unrecognized public token.'),
        (('mesonet api access','weather api access'),'Weather API disabled on this contract.'),
        (('origin','referer','referrer','ip address'),'Credential origin or network restriction.'),
        (('quota','usage limit','rate limit'),'Account limit reached.'),
        (('hfmetar','high frequency'),'High-frequency data permission.'),
        (('requested','history earlier'),'Query or dataset permission.'),
        (('unauthorized','access settings'),'Check Customer & contract > Access.')]:
        if any(word in msg for word in words):
            print(reason)
            return


def standard_probe(args):
    try:
        basic=dict(args,stid='KMIA',hfmetars=0,recent=120)
        data=json.loads(feeds.fetch('https://api.synopticdata.com/v2/stations/timeseries?'+urlencode(basic)))
        if data.get('STATION'):
            print('Standard Miami observations available. Check five-station or high-frequency permissions.')
        else:
            explain(data)
    except HTTPError as exc:
        print('Standard Miami query HTTP',exc.code)
        try:
            explain(json.loads(exc.read(8192)))
        except Exception:
            pass
    except Exception:
        print('Standard query inconclusive.')


def check(token):
    args=dict(stid=','.join(feeds.STATIONS),recent=45,units='metric',
              hfmetars=1,vars='air_temp',token=token)
    try:
        payload=json.loads(feeds.fetch('https://api.synopticdata.com/v2/stations/timeseries?'+urlencode(args)))
        code=payload.get('SUMMARY',{}).get('RESPONSE_CODE')
        if code is not None and str(code)!='1':
            print('Synoptic rejected the query, response code',int(code))
            return False
        rows=feeds.direct(payload)
    except HTTPError as exc:
        print('Synoptic HTTP',exc.code,{401:'Check the public token.',403:'Check account and dataset access.',429:'Quota or rate limit reached.'}.get(exc.code,'Request failed.'))
        if exc.code==403:
            try:
                explain(json.loads(exc.read(8192)))
            except Exception:
                pass
            standard_probe(args)
        return False
    except Exception as exc:
        print('Connection or data format problem',type(exc).__name__)
        return False
    now=time.time()
    fresh=0
    for station in feeds.STATIONS:
        ages=[now-r['obsTime'] for r in rows if r['icaoId']==station and r['obsTime']<=now]
        age=min(ages,default=None)
        print(station,'no observation' if age is None else f'{age/60:.1f} min old')
        fresh+=int(age is not None and age<=1200)
    print(f'{fresh}/5 stations within 20 minutes')
    return fresh>0


def main():
    if not sys.stdin.isatty():
        sys.exit('Run interactively in your Pi terminal.')
    token=getpass.getpass('Synoptic PUBLIC token (hidden): ').strip()
    if not token or not check(token):
        sys.exit('No change. No usable fresh data confirmed.')
    if input('Enable direct polling (up to 288 calls/day, check plan first)? [y/N] ').strip().lower()!='y':
        return
    root=feeds.a.m.ROOT
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=root,mode='w',delete=False) as f:
        f.write(token)
    os.replace(f.name,root/'synoptic.token')
    print('Enabled. Check atlas after the next five-minute cycle.')


if __name__=='__main__':
    main()
