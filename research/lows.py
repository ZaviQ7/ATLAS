"""Usage: python lows.py PATH_TO_IEM_CSV_GZ (pandas, numpy, scikit-learn).
Research only. Predict drop from the first standard-time hour to the coldest
hourly reading of a complete day. This proxy is not an official settlement.
Training through 2025. Test from Jan 2026. No intraday market prices used.
"""
import os,sys
os.environ.setdefault("OMP_NUM_THREADS","2")
import pandas as pd,numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor as R,HistGradientBoostingClassifier as C
df=pd.read_csv(sys.argv[1],na_values=['M','T'],low_memory=False)
print(len(df),df.station.unique())
tz={s:i for i,group in enumerate(['ATL BOS JFK MIA PHL','AUS DFW MSP OKC ORD','DEN PHX','LAX SEA SFO'],5) for s in group.split()}
df['dt']=pd.to_datetime(df.valid)-pd.to_timedelta(df.station.map(tz),unit='h')
df['day']=df.dt.dt.normalize()
df['hour']=df.dt.dt.hour
df=df.sort_values('dt').drop_duplicates(['station','day','hour'],keep='last')
df['lag']=df.groupby('station').tmpf.shift(3)
df['cloud']=df.skyc1.map(dict(CLR=0,FEW=1,SCT=2,BKN=3,OVC=4))
d=df[df.hour==0].copy().merge(df.groupby(['station','day']).tmpf.agg(['min','count']).reset_index())
d=d[(d['count']==24)&d.tmpf.notna()].copy()
d['drop']=d.tmpf-d['min']
d['sin']=np.sin(d.day.dt.dayofyear*.0172)
d['cos']=np.cos(d.day.dt.dayofyear*.0172)
d['spread']=d.tmpf-d.dwpf
d['trend']=d.tmpf-d.lag
x=d['tmpf dwpf sknt drct alti vsby cloud trend spread sin cos lat lon elevation'.split()].astype(float)
tr=d.day<'2026-01-01'
te=~tr
y=d['drop']
print(len(d),tr.sum(),te.sum(),d[te].day.max())
for key,model in [('pred',R(loss='absolute_error',random_state=1)),('lower',R(loss='quantile',quantile=.1,random_state=1)),('upper',R(loss='quantile',quantile=.9,random_state=1)),('prob',C(random_state=1))]:
 target=y if key!='prob' else y>=3
 model.fit(x[tr],target[tr])
 d.loc[te,key]=model.predict(x[te]) if key!='prob' else model.predict_proba(x[te])[:,1]
d['base']=d.station.map(d[tr].groupby('station')['drop'].median())
d['rate']=d.station.map(d[tr].groupby('station')['drop'].apply(lambda v:(v>=3).mean()))
t=d[te].copy()
t['err']=(t.pred-t['drop']).abs()
t['baseerr']=(t.base-t['drop']).abs()
t['cover']=t['drop'].between(t.lower,t.upper)
t['brier']=(t.prob-(t['drop']>=3).astype(int))**2
t['ref']=(t.rate-(t['drop']>=3).astype(int))**2
print(t[['drop','err','baseerr','cover','brier','ref','prob']].mean(),(t['drop']>=3).mean())
print(t.groupby('station')[['err','baseerr']].mean())
