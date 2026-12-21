"""Run offline with CSV.gz and folder of HIGH{series}.csv (date,value)."""
import sys, json, glob, math
import pandas as pd
import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from pathlib import Path

stations = {'MIA':5,'PHX':7,'ATL':5,'AUS':6,'PHL':5}
raw = pd.read_csv(sys.argv[1], na_values=['M','T'], low_memory=False)
df = raw[raw.station.isin(stations)].copy()
df['dt'] = pd.to_datetime(df.valid)-pd.to_timedelta(df.station.map(stations),unit='h')
df['day'] = df.dt.dt.normalize()
df['hour'] = df.dt.dt.hour
df = df.sort_values('dt').drop_duplicates(['station','day','hour'],keep='last')
d = df[df.hour==9].merge(df.groupby(['station','day']).tmpf.agg(['max','count']).reset_index())
d = d[d['count']==24].dropna(subset=['tmpf','dwpf','sknt']).copy()
d['spread'] = d.tmpf-d.dwpf
d['sin'] = np.sin(d.day.dt.dayofyear*.0172)
d['cos'] = np.cos(d.day.dt.dayofyear*.0172)
features = 'tmpf spread sknt sin cos lat lon'.split()
tr = d.day<'2026-01-01'
model = GradientBoostingRegressor(loss='huber',n_estimators=80,max_depth=3,min_samples_leaf=15,random_state=42)
model.fit(d.loc[tr,features],(d.tmpf-d['max'])[tr])
d['pred'] = d.tmpf-model.predict(d[features])
def export(tree,i=0):
    if tree.children_left[i]<0:
        return float(tree.value[i,0,0]*model.learning_rate)
    return [int(tree.feature[i]),float(tree.threshold[i]),export(tree,tree.children_left[i]),export(tree,tree.children_right[i])]
bundle = dict(base=float(model.init_.constant_[0,0]),trees=[export(t.tree_) for t in model.estimators_[:,0]],sites={})
all_scores=[]
for site in stations:
    series = 'PHIL' if site=='PHL' else site
    actual = pd.read_csv(Path(sys.argv[2])/(('HIGHT' if series in ('PHX','ATL') else 'HIGH')+series+'.csv'),names=['day','actual'],header=0,parse_dates=['day'])
    a = d[(d.station==site)&~tr].merge(actual,on='day')
    cal = a[a.day<'2026-06-01']
    test = a[a.day>='2026-06-01']
    err = (cal.actual-cal.pred).to_numpy()
    print(site,len(err),len(test)); assert len(err)>=25 and len(test)>=20
    bundle['sites'][series]=[float(a.lat.iloc[0]),float(a.lon.iloc[0]),err.round(4).tolist()]
    # Score CDF over all integer thresholds (ranked probability score).
    grid=np.arange(-60,151)
    scores=[]
    for _,row in test.iterrows():
        def score(samples):
            cdf=(samples[:,None]<grid+.5).mean(axis=0)
            return ((cdf-(row.actual<=grid))**2).sum()
        scores.append([abs(row.pred+np.median(err)-row.actual),score(row.pred+err),score(row.tmpf+(cal.actual-cal.tmpf).to_numpy())])
    print(series,len(cal),len(test),np.mean(scores,axis=0))
    all_scores.extend(scores)
print(tr.sum(),len(all_scores),np.mean(all_scores,axis=0))
Path('high_model.json').write_text(json.dumps(bundle,separators=(',',':'))+'\n')
