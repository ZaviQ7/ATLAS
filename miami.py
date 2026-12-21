"""Read-only Miami market recorder. Linux, Python 3.9+."""
import argparse
import fcntl
import gzip
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
ROOT = Path.home() / ".local/share/atlas-miami"
DAYS, CAP, RESERVE = 120, 256 * 1024, 2 * 1024**3
API = "https://api.elections.kalshi.com/trade-api/v2/markets?"
WX = "https://aviationweather.gov/api/data/metar?ids=KMIA&format=json"


def get(url):
    req = Request(url, headers={"User-Agent": "ATLAS-Miami-Research/1.0"})
    with urlopen(req, timeout=15) as res:
        return json.loads(res.read(1024 * 1024))


def room():
    p = ROOT
    while not p.exists():
        p = p.parent
    if shutil.disk_usage(p).free < RESERVE + CAP + 65536:
        raise RuntimeError("Paused to preserve 2 GiB free")


def save(path, record):
    data = gzip.compress(json.dumps(record, separators=(",", ":")).encode(), 1)
    if len(data) > CAP:
        raise RuntimeError("Daily file limit reached")
    room()
    tmp = ROOT / "pending"
    with tmp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def load(path):
    with gzip.open(path) as f:
        return json.loads(f.read(2**21))


def records():
    for path in sorted(ROOT.glob("day-???.gz")):
        yield path, load(path)


def event(day):
    month = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()[day.month-1]
    return f"KXHIGHMIA-{day.year%100:02}{month}{day.day:02}"


def markets(name):
    rows = get(API + "event_ticker=" + name)["markets"]
    return [m for m in rows if m["event_ticker"] == name]


def settle(today):
    for path, r in records():
        if r["day"] >= today or "results" in r or time.time()-r.get("checked", 0) < 21600:
            continue
        rows = markets(r["event"])
        results = {m["ticker"]: m["result"] for m in rows
                   if m["status"] == "finalized" and m["result"] in ("yes", "no")}
        if results and r["contracts"].keys() <= results.keys():
            r["results"] = results
        r["checked"] = int(time.time())
        save(path, r)
        break


def snapshot(r):
    wx = next(x for x in get(WX) if x["icaoId"] == "KMIA")
    observed = int(wx["obsTime"])
    temp = round(float(wx["temp"])*1.8+32, 2)
    rows = markets(r["event"])
    now = int(time.time())
    if datetime.fromtimestamp(now, ET).date().isoformat() != r["day"]:
        raise ValueError("Date changed")
    valid = (0 <= now-observed <= 5400 and
             datetime.fromtimestamp(observed, ET).date().isoformat() == r["day"])
    quotes = {}
    for m in rows:
        if m["status"] != "active":
            continue
        ticker = m["ticker"]
        kind = m["strike_type"]
        upper = m["cap_strike"] - int(kind == "less") if kind in ("less", "between") else None
        meta = [upper, m["rules_primary"], m["rules_secondary"]]
        if r["contracts"].setdefault(ticker, meta) != meta:
            raise ValueError("Contract changed")
        bid, ask, qty, depth = [float(m[k]) for k in (
            "yes_bid_dollars", "yes_ask_dollars", "yes_bid_size_fp", "yes_ask_size_fp")]
        quotes[ticker] = [bid, ask, qty, depth]
        # One simulated NO per day. Pay one extra cent and assume two cents fees.
        if (valid and upper is not None and temp >= upper + 1.5
                and 0.05 <= bid < ask <= 1 and qty >= 1 and "paper" not in r):
            r["paper"] = [ticker, now, round(1-bid+0.03, 4)]
    if not quotes:
        raise ValueError("No active Miami contracts")
    r["samples"].append([now, observed, temp, valid, quotes])
    return len(quotes)


def collect():
    room()
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (ROOT / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        day = datetime.now(ET).date()
        today = day.isoformat()
        try:
            settle(today)
        except (OSError, ValueError, KeyError) as error:
            print("Settlement delayed", error, file=sys.stderr)
        path = ROOT / f"day-{day.toordinal()%DAYS:03}.gz"
        r = load(path) if path.exists() else {}
        if r.get("day") != today:
            r = dict(day=today, event=event(day), contracts={}, samples=[])
        if r["samples"] and time.time()-r["samples"][-1][0] < 280:
            return
        count = snapshot(r)
        save(path, r)
        print(today, count, "quotes saved", r["samples"][-1][2], "F")


def report():
    days = [r for _, r in records()]
    trades = [r for r in days if "paper" in r]
    done = [r for r in trades if "results" in r]
    wins = sum(r["results"][r["paper"][0]] == "no" for r in done)
    cost = sum(r["paper"][2] for r in done)
    print(len(days), "days recorded,", sum(len(r["samples"]) for r in days), "snapshots")
    print(len(done), "settled paper trades,", len(trades)-len(done), "pending,",
          wins, "wins, modeled net $%.4f" % (wins-cost))
    if days:
        latest = max(days, key=lambda r: r["day"])["samples"][-1]
        print("Latest ET", datetime.fromtimestamp(latest[0], ET),
              "KMIA", latest[2], "F, usable:", latest[3])
    print("Data bytes:", sum(p.stat().st_size for p in ROOT.glob("*") if p.is_file()))
    room()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["collect", "report"])
    args = parser.parse_args()
    try:
        collect() if args.command == "collect" else report()
    except Exception as exc:
        sys.exit(str(exc))
