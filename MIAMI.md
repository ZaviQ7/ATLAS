# ATLAS • Miami weather paper test

A read-only experiment for KXHIGHMIA. No credentials, orders, Discord sends or paid feeds.
Requires Linux, Python 3.9+ with US time zones, and a systemd user session for scheduling.

## Raspberry Pi

Run as your regular user. Check free space first. Skip installation if home has less than 2.1 GiB free.

```sh
df -h "$HOME"
git clone https://github.com/ZaviQ7/ATLAS.git
cd ATLAS
python3 -B -m unittest -v
python3 -B miami.py collect
python3 -B miami.py report
```

After a successful snapshot, enable five-minute polling with the following commands.

```sh
sh install.sh
systemctl --user list-timers atlas-miami.timer
loginctl show-user "$USER" -p Linger
```

If Linger is no and you want polling across logouts and reboots, run
`loginctl enable-linger "$USER"`. This applies to all your user services.
Rerun install.sh after code updates. Check the latest timestamp regularly with
`python3 -B miami.py report`. To diagnose stale data, run collect manually.
Stop scheduling with `systemctl --user disable --now atlas-miami.timer`.
An active sample can finish. Data remains in ~/.local/share/atlas-miami.

## Storage

120 rotating gzip slots keyed by Eastern date modulo 120, each capped at 256 KiB.
At most 30 MiB of snapshots plus one 256 KiB temporary file, independent of runtime.
Old slots are replaced on reuse. Gaps can leave older dates. Reports cover retained data only.
A full slot stops new writes to that slot. The collector checks for 2 GiB free plus
write headroom before collection and replacement. Other processes can still fill the disk.
Atomic replacement rewrites the current compressed day each poll, so cumulative SD writes
exceed stored bytes. No application log files. Systemd may retain service events in the system journal.

## Experiment

Each sample stores receipt epoch, KMIA observation epoch, Fahrenheit temperature, freshness flag,
and quotes by ticker [YES bid, YES ask, bid size, ask size]. Quotes and observation are sequential
public requests, not synchronized. Contract metadata preserves upper bound and rule texts.
Sources are aviationweather.gov/api/data/metar and Kalshi trade-api/v2/markets.

Once per Eastern day, flag the first active bounded contract in API order whose upper integer
temperature is at least 1.5 F below a same-day observation no older than 90 minutes.
Require a positive spread, YES bid of at least 5 cents and bid depth of at least one.
Model one NO at 1 minus YES bid plus 1 cent slippage and 2 cents assumed fee.
These are scenario assumptions, not verified fills or a live fee calculation.
KMIA is a proxy. Different reporting windows, rounding, revisions and settlement sources
can invalidate a signal. Only finalized Kalshi yes/no results count. The recorder checks one
eligible previous day per poll, retrying incomplete results after six hours. Missing or
nonbinary results stay pending until resolved or overwritten.

Zero signals is a valid result. Do not infer an edge from a few wins. Check missed days,
pending results, available depth and sensitivity to costs. Freeze any revised rule before
testing on fresh dates. This is a single lag hypothesis, not a trained forecast model.
