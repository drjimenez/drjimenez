"""Simulación Lucid 50K Flex: consistencia 40/50 %, límite diario on/off, riesgo y tope de ganancia diaria."""
import sys,json; sys.path.insert(0,'signals'); import prop_sim as ps, research as rs, pandas as pd, numpy as np
cfg=rs.ASSETS['MNQ']; pv=cfg['point_value']; cost=cfg['cost_pts']
sess=rs.load_sessions('MNQ'); days=[str(d.date()) for d in sorted(sess)]
base=json.load(open('signals/prop_rules.json'))
tr=rs.orb(sess,'MNQ',n=5,rr=0,stop_mode='mid',trend_filter=True)
def daily(risk, cap=None):
    p=pd.Series(0.0,index=days)
    for t in tr:
        k=min(int(risk//((t.risk_pts+cost)*pv)),40)
        if k==0: continue
        if cap:  # salir al alcanzar cap USD de ganancia (objetivo en precio), simulado barra a barra
            b=sess[pd.Timestamp(t.day,tz='America/New_York')]
            ei=list(b.index.time.astype(str)).index(t.entry_time)
            tgt_pts=cap/(k*pv)+cost
            xp,_,_=rs._walk(b,ei+1,t.side,t.entry,t.stop,t.entry+t.side*tgt_pts,cost)
            p[t.day]=(t.side*(xp-t.entry)-cost)*pv*k
        else:
            p[t.day]=t.pnl_pts*pv*k
    return p.to_numpy()
rng=np.random.default_rng(1)
rows=[]
for cons in [0.4,0.5]:
  for dll in [1200,0]:
    for risk in [150,200,300,400]:
      for cap in [None,1100,1400]:
        if cap and cap>cons*3000*1.2: continue
        d=daily(risk,cap); r={**base,"consistency":cons,"daily_loss_limit":dll}
        s=ps.simulate(d,r,1,n_sims=6000); ne=ps.simulate(rng.permutation(d-d.mean()),r,1,n_sims=6000)
        rows.append(dict(cons=cons,dll=dll or "OFF",risk=risk,cap=cap or "-",pass_pct=s['pass_prob'],
          dias_med=s['median_days'],en_15d=s['p_within_15_days'],azar=ne['pass_prob'],ventaja=round(s['pass_prob']-ne['pass_prob'],1),usd_dia=round(d.mean(),1)))
df=pd.DataFrame(rows); print(df.to_string(index=False)); df.to_csv('signals/results/lucid_flex_50k.csv',index=False)
