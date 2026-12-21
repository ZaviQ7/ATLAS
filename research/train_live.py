"""Rebuild with the IEM CSV.gz and the same archived expiration CSVs as v2/v3."""
from pathlib import Path
import sys,json
import pandas as pd
import numpy as np
from sklearn.ensemble import GradientBoostingRegressor

offset={'MIA':5,'ATL':5,'PHL':5,'PHX':7,'AUS':6}
raw=pd.read_csv(sys.argv[1],na_values=['M','T'],low_memory=False)
d=raw[raw.station.isin(offset)].copy()
dt=pd.to_datetime(d.valid)-pd.to_timedelta(d.station.map(offset),unit='h')
d['day']=dt.dt.normalize()
d['hour']=dt.dt.hour
d=d.sort_values('valid').drop_duplicates(['station','day','hour'],keep='last')
g=d.groupby(['station','day'])
d=d[g.tmpf.transform('count')==24].copy()
g=d.groupby(['station','day'])
d['trend']=g.tmpf.diff().fillna(0)
d['spread']=d.tmpf-d.dwpf
d['cloud']=d.skyc1.map(dict(CLR=0,SKC=0,FEW=1,SCT=2,BKN=3,OVC=4)).fillna(2)
d['sin']=np.sin(d.day.dt.dayofyear*.0172)
d['cos']=np.cos(d.day.dt.dayofyear*.0172)
cols='hour tmpf spread sknt cloud trend sin cos lat lon gap'.split()
def tree(t,i=0):
    if t.children_left[i]<0:
        return round(float(t.value[i,0,0]*.1),6)
    return [int(t.feature[i]),round(float(t.threshold[i]),6),tree(t,t.children_left[i]),tree(t,t.children_right[i])]
for kind,sign in [('high',1),('low',-1)]:
    d['bound']=g.tmpf.cummax() if sign==1 else g.tmpf.cummin()
    d['gap']=sign*(d.bound-d.tmpf)
    y=sign*(g.tmpf.transform('max' if sign==1 else 'min')-d.bound)
    tr=(d.day<'2026-01-01') & d[cols].notna().all(axis=1)
    reg=GradientBoostingRegressor(n_estimators=68,max_depth=3,min_samples_leaf=60,random_state=42)
    reg.fit(d.loc[tr,cols],y[tr])
    bundle=dict(base=float(reg.init_.constant_[0,0]),trees=[tree(t.tree_) for t in reg.estimators_[:,0]],sites={})
    scores=[]
    for site in offset:
        code='PHIL' if site=='PHL' else site
        prefix=('HIGHT' if site in ['PHX','ATL'] else 'HIGH') if sign==1 else 'LOWT'
        raw=pd.read_csv(Path(sys.argv[2])/(prefix+code+'.csv'),names=['day','final'],header=0,parse_dates=['day'])
        a=d[(d.station==site)&(d.day>='2026-01-01')].dropna(subset=cols).merge(raw,on='day')
        a['rem']=reg.predict(a[cols])
        a['err']=sign*(a.final-a.bound)-a.rem
        bands=[]
        for band in range(6):
            z=a[a.hour//4==band]
            cal=z[z.day<'2026-06-01']
            assert len(cal)>=40
            errs=np.quantile(cal.err,(np.arange(100)+.5)/100).round(3)
            bands.append(errs.tolist())
            for r in z[z.day>='2026-06-01'].itertuples():
                vals=np.floor(r.bound+sign*np.maximum(0,r.rem+errs)+.5)
                scores.append([abs(np.median(vals)-r.final),abs(np.floor(r.bound+.5)-r.final)])
        bundle['sites'][code]=[float(a.lat.iloc[0]),float(a.lon.iloc[0]),bands]
    # Validate the compact tree representation against the fitted estimator.
    def compact(x):
        value=bundle['base']
        for t in bundle['trees']:
            while isinstance(t,list):
                t=t[2 if x[t[0]]<=t[1] else 3]
            value+=t
        return value
    check=d[(d.day>='2026-06-01')].dropna(subset=cols)[cols].astype('float32')
    delta=np.abs(np.array([compact(row) for row in check.to_numpy()])-reg.predict(check))
    print('Export error (mean, max)',delta.mean(),delta.max())
    assert delta.mean()<.01
    print(kind,tr.sum(),len(scores),np.mean(scores,axis=0))
    Path('live_'+kind+'.json').write_text(json.dumps(bundle,separators=(',',':'))+'\n')
