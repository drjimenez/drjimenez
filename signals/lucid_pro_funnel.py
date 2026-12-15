"""Embudo completo Lucid 50K Pro: evaluación (sin consistencia, mín. 1 día, EOD $2.000, DLL $1.200)
-> fondeada (retiros cada 3 días; consistencia de retiro desconocida: se prueban 0/40/50 %).
Coste por intento: $126 (precio con cupón y reset, captura del usuario)."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import funded_sim as f  # noqa: E402
import prop_sim as ps  # noqa: E402

FEE = 126
EVAL = {**json.loads((HERE / "prop_rules.json").read_text()), "consistency": 0, "min_days": 1}

if __name__ == "__main__":
    f.PAYOUT_EVERY = 3
    rng = np.random.default_rng(1)
    rows = []
    for risk in [100, 150, 200, 300]:
        d = f.strategy_daily(risk)
        ne = rng.permutation(d - d.mean())
        ev = ps.simulate(d, EVAL, 1, n_sims=8000)
        ev0 = ps.simulate(ne, EVAL, 1, n_sims=8000)
        for top in [52100, 53000, 54000, 55000, 56000]:
            f.BUFFER_TOP = top
            for cons in [0.4]:
                fu = f.funded(d, 1200, cons, n_sims=6000, min_profit=500)
                fu0 = f.funded(ne, 1200, cons, n_sims=6000, min_profit=500)
                p, p0 = ev["pass_prob"] / 100, ev0["pass_prob"] / 100
                rows.append(dict(riesgo=risk, aprueba=ev["pass_prob"], dias_aprobar=ev["median_days"],
                                 colchon=top - 50100, consist_retiro=cons or "no",
                                 retiro_medio_fondeada=fu["retiro_medio"], cobra=fu["p_algun_retiro"],
                                 ev_por_intento=round(p * fu["retiro_medio"] - FEE),
                                 intentos_por_fondeada=round(1 / p, 1),
                                 ev_azar=round(p0 * fu0["retiro_medio"] - FEE)))
    df = pd.DataFrame(rows)
    print(df.to_string(index=False))
    df.to_csv(HERE / "results" / "lucid_pro_funnel.csv", index=False)
