"""Replay Jan-calibrated vs uncalibrated February 2026, using saved pre-2026 trees."""
from pathlib import Path
import sys,json
import pandas as pd
import numpy as np

df=pd.read_csv(sys.argv[1],na_values=['M','T'],low_memory=False)
offset={'MIA':5,'ATL':5,'PHL':5,'PHX':7,'AUS':6}
d=df[df.station.isin(offset)&df.valid.str.startswith(('2026-01','2026-02','2026-03-01'))].copy()
dt=pd.to_datetime(d.valid)-pd.to_timedelta(d.station.map(offset),unit='h')
d['day']=dt.dt.normalize()
d['hour']=dt.dt.hour
d=d.sort_values('valid').drop_duplicates(['station','day','hour'],keep='last')
d=d[d.groupby(['station','day']).tmpf.transform('count')==24].copy()
g=d.groupby(['station','day'])
d['trend']=g.tmpf.diff().fillna(0)
d['spread']=d.tmpf-d.dwpf
d['cloud']=d.skyc1.map(dict(CLR=0,SKC=0,FEW=1,SCT=2,BKN=3,OVC=4)).fillna(2)
d['sin']=np.sin(d.day.dt.dayofyear*.0172)
d['cos']=np.cos(d.day.dt.dayofyear*.0172)
cols='hour tmpf spread sknt cloud trend sin cos lat lon gap'.split()
for kind,sign in [('high',1),('low',-1)]:
    bundle=json.loads(Path('live_'+kind+'.json').read_text())
    d['bound']=g.tmpf.cummax() if sign==1 else g.tmpf.cummin()
    d['gap']=sign*(d.bound-d.tmpf)
    def run(x):
        v=bundle['base']
        for node in bundle['trees']:
            while isinstance(node,list):
                node=node[2 if x[node[0]]<=node[1] else 3]
            v+=node
        return v
    for station in offset:
        city='PHIL' if station=='PHL' else station
        prefix=('HIGHT' if city in ('ATL','PHX') else 'HIGH') if sign==1 else 'LOWT'
        y=pd.read_csv(Path(sys.argv[2])/(prefix+city+'.csv'),names=['day','actual'],header=0,parse_dates=['day'])
        z=d[d.station==station].dropna(subset=cols).merge(y,on='day')
        z['pred']=[run(x) for x in z[cols].to_numpy()]
        z['error']=sign*(z.actual-z.bound)-z.pred
        z['band']=z.hour//4
        jan=z[z.day.dt.month==1]
        feb=z[z.day.dt.month==2].copy()
        if jan.day.nunique()<15 or feb.day.nunique()<20:
            print(city,kind,'insufficient dates')
            continue
        adj=feb.band.map(jan.groupby('band').error.median())
        def mae(correction):
            return abs(feb.actual-(feb.bound+sign*(feb.pred+correction).clip(lower=0))).mean()
        print(city,kind,feb.day.nunique(),round(mae(0),3),round(mae(adj),3))
