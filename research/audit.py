"""Run with python audit.py PATH_TO_SHADOW_DB. Requires pandas and numpy.
Reads public Kalshi outcomes. Writes no files. Use on a research computer.
"""
import sys
import time
import json
import sqlite3
import urllib.request
from pathlib import Path
import numpy as np
import pandas as pd

def markets(series, archived):
    base = "https://api.elections.kalshi.com/trade-api/v2/"
    url = base + ("historical/" if archived else "") + "markets?series_ticker=" + series + "&limit=1000"
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=40) as response:
                rows = json.load(response)["markets"]
            return {m["ticker"]: m["result"] for m in rows
                    if m["status"] == "finalized" and m["result"] in ("yes", "no")}
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2**attempt)

def resolve(tickers):
    outcomes = {}
    for series, group in tickers.groupby(tickers.str.split("-").str[0]):
        for archived in (True, False):
            outcomes.update(markets(series, archived))
            if group.isin(outcomes.keys()).all():
                break
    return outcomes

def audit(path, outcomes=None):
    with sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True) as db:
        p = pd.read_sql("select * from positions", db)
        f = pd.read_sql("select ticker,side,notional_cc,fee_cc from fills", db)
    p = p.merge(f, on=["ticker","side"], how="outer", validate="one_to_one")
    if not ((p.notional_cc+p.fee_cc == p.total_cost_cc) & (p.quantity == 1)).all():
        raise ValueError("Expected one single-contract fill per position with reconciled costs")
    if outcomes is None:
        outcomes = resolve(p.ticker)
    p["official"] = p.ticker.map(outcomes)
    p["date"] = p.ticker.str.split("-").str[1]
    p["net"] = 10000*(p.official == p.side).astype(int)-p.total_cost_cc
    missing = p.official.isna()
    print("Unmatched or unresolved", p.loc[missing,"ticker"].tolist())
    if (missing & p.status.eq("settled")).any():
        raise ValueError("Incomplete archive coverage. Check pagination before reporting ROI")
    p = p[~missing]
    s = p[p.status.eq("settled")]
    print(s.loc[s.net.ne(s.settlement_credit_cc-s.total_cost_cc),
                ["ticker","side","settlement_result","official","net"]].to_string(index=False))
    for label, frame in [("Originally settled",s),("All resolved",p)]:
        for kind in ["KX","KXLOW","KXHIGH"]:
            x = frame[frame.ticker.str.startswith(kind)]
            if x.empty:
                continue
            a = x.groupby("date")[["net","total_cost_cc"]].sum().values
            # Keep trades from each target date together when resampling.
            b = a[np.random.default_rng(41).integers(len(a),size=(20000,len(a)))].sum(axis=1)
            ci = np.percentile(100*b[:,0]/b[:,1],[2.5,97.5])
            print(label, kind, len(x), "positions", len(a), "dates",
                  "net $%.4f" % (x.net.sum()/10000),
                  "ROI %.2f%%" % (100*x.net.sum()/x.total_cost_cc.sum()), "95% interval", ci)

if __name__ == "__main__":
    audit(sys.argv[1])
