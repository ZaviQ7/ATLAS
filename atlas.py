"""ATLAS v2. Public data only. Times use local standard hours, including summer."""
import fcntl
import json
import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import miami as m

MODEL = json.loads(Path(__file__).with_name("v2_model.json").read_text())
SITES = {"MIA": ("KMIA",5), "ATL": ("KATL",5), "PHIL": ("KPHL",5),
         "AUS": ("KAUS",6), "PHX": ("KPHX",7)}
WX = m.WX.replace("KMIA", ",".join(s[0] for s in SITES.values())) + "&hours=4"
m.CAP = 224*1024
LIMIT = 256*1024


def distribution(city, day, obs):
    lat, lon, errors = MODEL["sites"][city]
    angle = day.timetuple().tm_yday * .0172
    temp = 32+1.8*float(obs["temp"])
    x = [temp, 1.8*(obs["temp"]-obs["dewp"]), float(obs["wspd"]),
         math.sin(angle), math.cos(angle), lat, lon]
    if not all(map(math.isfinite,x)):
        raise ValueError("Incomplete observation")
    drop = MODEL["base"]
    for node in MODEL["trees"]:
        while isinstance(node,list):
            node = node[2 if x[node[0]] <= node[1] else 3]
        drop += node
    return [math.floor(temp-drop+e+.5) for e in errors]


def bounds(row):
    kind = row["strike_type"]
    if kind == "greater":
        return row["floor_strike"]+1, 1000
    if kind == "less":
        return -1000, row["cap_strike"]-1
    if kind == "between":
        return row["floor_strike"], row["cap_strike"]
    raise ValueError("Unknown strike")


def book(city, day):
    name = "KXLOWT"+city+"-"+m.event(day).split("-")[1]
    rows = m.markets(name)
    station = "CLI"+SITES[city][0][1:]
    quotes = {}
    for row in rows:
        rule = row["rules_primary"]
        if (row["status"] != "active" or "minimum temperature" not in rule
                or f"({station})" not in rule or "The Weather Company" not in rule):
            raise ValueError("Inactive or changed contract")
        bid, ask, bsize, asize = [float(row[k]) for k in (
            "yes_bid_dollars","yes_ask_dollars","yes_bid_size_fp","yes_ask_size_fp")]
        quotes[row["ticker"]] = [*bounds(row),bid,ask,bsize,asize]
    ranges = sorted(q[:2] for q in quotes.values())
    if (not ranges or ranges[0][0]!=-1000 or ranges[-1][1]!=1000
            or any(a[1]+1!=b[0] for a,b in zip(ranges,ranges[1:]))):
        raise ValueError("Incomplete market strip")
    return name, quotes


def price(q, side):
    lo,hi,bid,ask,bsize,asize = q
    if not 0 < bid < ask < 1 or ask-bid > .100001:
        return None
    px, depth = (ask,asize) if side=="yes" else (1-bid,bsize)
    if depth >= 1:
        return round(px+.03,5)  # two cents fee allowance, one cent slippage


def choose(quotes, values):
    probs, candidates = {}, []
    for ticker,q in quotes.items():
        prob = sum(q[0]<=v<=q[1] for v in values)/len(values)
        probs[ticker] = prob
        for side,p in [('yes',prob),('no',1-prob)]:
            cost = price(q, side)
            if cost and .05 <= p <= .95 and p-cost >= .08:
                candidates.append((p-cost,ticker,side,cost))
    return probs, max(candidates,default=None)


def sample(city, day, weather, now):
    station, offset = SITES[city]
    start = datetime(day.year,day.month,day.day,tzinfo=timezone.utc).timestamp()+3600*offset
    obs = max((x for x in weather if x["icaoId"]==station and
               start<=x["obsTime"]<start+3600 and 0<=now-x["obsTime"]<=3600),
              key=lambda x:x["obsTime"], default=None)
    if not obs:
        raise ValueError("Missing first-hour weather")
    values = distribution(city, day, obs)
    name, quotes = book(city,day)
    probs, signal = choose(quotes, values)
    return dict(event=name, captured=int(time.time()), quotes=quotes, probs=probs,
                weather=[obs[k] for k in ("icaoId","obsTime","temp","dewp","wspd")],
                signal=signal)


def confirm(item, quotes, now):
    edge,ticker,side,initial = item["signal"]
    cost = price(quotes[ticker],side)
    item["recheck"] = [now,quotes[ticker]]
    if cost and cost<=initial and 240<=now-item["captured"]<=600:
        item["paper"] = [ticker,side,initial]


def store(path, record):
    high = path.with_name(path.name.replace("low-","day-"))
    size = high.stat().st_size if high.exists() else 0
    old = m.CAP
    try:
        m.CAP = min(32768,LIMIT-size)
        m.save(path,record)
    finally:
        m.CAP = old


def settle_one(now):
    pending = []
    for path in m.ROOT.glob("low-???.gz"):
        record = m.load(path)
        for item in record["sites"].values():
            if ("winner" not in item and now-item["captured"]>86400
                    and now-item.get("checked",0)>21600):
                pending.append((item.get("checked",0),path,record,item))
    if not pending:
        return
    _,path,record,item = min(pending,key=lambda x:x[0])
    item["checked"] = now
    try:
        rows = m.markets(item["event"])
        results = {r["ticker"]:r["result"] for r in rows if r["status"]=="finalized"
                   and r["result"] in ("yes","no")}
        winners = [k for k,v in results.items() if v=="yes"]
        if results.keys()==item["quotes"].keys() and len(winners)==1:
            item["winner"] = winners[0]
    finally:
        store(path,record)


def lows():
    m.room()
    with (m.ROOT/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        utc = datetime.now(timezone.utc)
        day = utc.date()
        now = int(utc.timestamp())
        path = m.ROOT/f"low-{day.toordinal()%120:03}.gz"
        record = m.load(path) if path.exists() else {}
        if record.get("day")!=day.isoformat():
            record = dict(day=day.isoformat(),sites={})
        weather = None
        for city,(_,offset) in SITES.items():
            elapsed = (utc.hour-offset)*60+utc.minute
            item = record["sites"].get(city)
            try:
                if item and item["signal"] and "recheck" not in item and 240<=now-item["captured"]<=600:
                    confirm(item,book(city,day)[1],int(time.time()))
                elif not item and 60<=elapsed<90:
                    if weather is None:
                        weather = m.get(WX)
                    record["sites"][city] = sample(city,day,weather,now)
                    record.pop(city,None)
                else:
                    continue
            except Exception as exc:
                record[city] = str(exc)[:120]
            store(path,record)
        if not 6<=utc.hour<=8:
            settle_one(now)


def report():
    m.report()
    print("ATLAS v2 | daily lows | simulated only")
    records = sorted([m.load(p) for p in m.ROOT.glob("low-???.gz")],key=lambda r:r["day"])
    for city in SITES:
        items = [r["sites"][city] for r in records if city in r["sites"]]
        done = [i for i in items if "winner" in i]
        trades = [i["paper"] for i in items if "paper" in i]
        net = 0
        scores, paired = [], []
        for i in done:
            if "paper" in i:
                k,side,cost = i["paper"]
                net += int((k==i["winner"])==(side=="yes"))-cost
            scores.append(sum((p-int(k==i["winner"]))**2 for k,p in i["probs"].items()))
            mid = {k:(q[2]+q[3])/2 for k,q in i["quotes"].items()}
            if all(0<q[2]<q[3]<1 for q in i["quotes"].values()):
                total = sum(mid.values())
                paired.append(scores[-1]-sum((v/total-int(k==i["winner"]))**2 for k,v in mid.items()))
        print(city,len(items),"forecasts",len(done),"resolved",len(trades),"paper entries",
              "settled net $%.4f"%net,"Brier",round(sum(scores)/len(scores),4) if scores else "-",
              "vs mid",round(sum(paired)/len(paired),4) if paired else "-", "paired",len(paired),
              items[-1]["event"] if items else "waiting")
    if records:
        print("Latest window",records[-1]["day"],{k:v for k,v in records[-1].items() if k in SITES})


if __name__=="__main__":
    command = sys.argv[1]
    if command=="collect":
        try:
            m.collect()
        finally:
            lows()
    elif command=="report":
        report()
    elif command=="probe":
        weather = m.get(WX)
        for city,(station,offset) in SITES.items():
            day = (datetime.now(timezone.utc)-timedelta(hours=offset)).date()
            obs = next(o for o in weather if o["icaoId"]==station)
            distribution(city,day,obs)
            name,quotes = book(city,day)
            print(name,station,len(quotes),"contracts verified")
    else:
        sys.exit("Choose collect, report or probe")
