"""Embudo LucidFlex 25K con las reglas de las capturas del usuario (2026-12-19).
Evaluación: objetivo $1.250, pérdida máx. $1.000 EOD, DLL $600, consistencia 40 % (o 50 %), máx. 20 micros.
Fondeada: pérdida máx. $1.000, DLL $600, SIN consistencia, 5 días entre retiros. Coste: $54,20 por intento.
SUPUESTOS: el drawdown se bloquea en $25.100 al llegar a $26.100 (como la 50K); retiro mínimo $250 de beneficio
en el ciclo; reparto 90 %; el plan de escalado (límite de contratos al principio) no se modela."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import funded_sim as f  # noqa: E402
import prop_sim as ps  # noqa: E402
import research as rs  # noqa: E402
import research_v2 as v2  # noqa: E402
import research_user as ru  # noqa: E402

FEE = 54.20
f.START, f.DD, f.LOCK_AT, f.BUFFER_TOP, f.PAYOUT_EVERY = 25_000, 1_000, 26_100, 26_100, 5


def funnel(d, cons, rng):
    ev_rules = dict(profit_target=1250, max_drawdown=1000, drawdown_type="eod_trailing", trail_lock=100,
                    daily_loss_limit=600, consistency=cons, min_days=2, max_days=60)
    ne = rng.permutation(d - d.mean())
    ev, ev0 = ps.simulate(d, ev_rules, 1, n_sims=8000), ps.simulate(ne, ev_rules, 1, n_sims=8000)
    fu = f.funded(d, 600, 0, n_sims=6000, min_profit=250)
    fu0 = f.funded(ne, 600, 0, n_sims=6000, min_profit=250)
    return dict(aprueba=ev["pass_prob"], dias=ev["median_days"], cobra=fu["p_algun_retiro"],
                retiro_medio=fu["retiro_medio"], ev_intento=round(ev["pass_prob"] / 100 * fu["retiro_medio"] - FEE),
                ev_azar=round(ev0["pass_prob"] / 100 * fu0["retiro_medio"] - FEE))


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    rng = np.random.default_rng(1)
    sess = rs.load_sessions("MNQ")
    days = sorted(sess)
    tr = v2.reentry(sess, 2)
    rows = []
    for cons in (0.4, 0.5):
        for risk in (50, 75, 100, 150):
            d = v2.daily_usd_multi(tr, days, risk)
            rows.append(dict(metodo=f"Sistema, riesgo ${risk}", consistencia=cons, **funnel(d, cons, rng)))
    bk = ru.baskets()
    bdays = [str(x.date()) for x in sorted(bk)]
    for key in [(15, 200, None, True), (15, 200, 400, True)]:
        df = ru.run(bk, n=key[0], init_loss=key[1], daily_goal=key[2], second=key[3])
        p = pd.Series(0.0, index=bdays)
        p.update(df.groupby("day").pnl.sum())
        for cons in (0.4, 0.5):
            rows.append(dict(metodo=f"Tu método (stop ini $200{', meta $400' if key[2] else ''})", consistencia=cons,
                             **funnel(p.to_numpy(), cons, rng)))
    out = pd.DataFrame(rows)
    print(out.to_string(index=False))
    out.to_csv(HERE / "results" / "lucid_flex25k_funnel.csv", index=False)
