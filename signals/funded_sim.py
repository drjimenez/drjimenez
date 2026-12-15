"""Simulación de la etapa fondeada (LucidPro Funded) y del embudo completo evaluación -> retiros.

Reglas confirmadas por el usuario: drawdown EOD trailing de $2.000 sobre el mayor cierre diario; se bloquea
en $50.100 cuando el balance llega a $52.100. DLL $1.200 (ON) u OFF.
Lucid 50K Pro Funded (captura): retiro con >= $500 de beneficio en el ciclo, 3 días entre retiros,
consistencia 40 %. SUPUESTOS (no confirmados, editables abajo): retiro cada 5 días de trading (captura: "5 days to payout"),
se retira todo lo que exceda $52.100 (se conserva el colchón de $2.000 sobre el suelo bloqueado),
reparto 90 % para el trader, consistencia opcional sobre el beneficio desde el último retiro.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research as rs  # noqa: E402

START, DD, LOCK_AT, BUFFER_TOP = 50_000, 2_000, 52_100, 52_100
PAYOUT_EVERY, SPLIT, HORIZON = 5, 0.90, 250  # días de trading (~1 año)


def strategy_daily(risk, max_micros=40):
    cfg = rs.ASSETS["MNQ"]
    sess = rs.load_sessions("MNQ")
    days = [str(d.date()) for d in sorted(sess)]
    p = pd.Series(0.0, index=days)
    for t in rs.orb(sess, "MNQ", n=5, rr=0, stop_mode="mid", trend_filter=True):
        k = min(int(risk // ((t.risk_pts + cfg["cost_pts"]) * cfg["point_value"])), max_micros)
        p[t.day] = t.pnl_pts * cfg["point_value"] * k
    return p.to_numpy()


def funded(pnl, dll=1200, consistency=0.0, n_sims=10000, seed=3, min_profit=0.0):
    rng = np.random.default_rng(seed)
    n = len(pnl)
    paid = np.zeros(n_sims); alive_days = np.zeros(n_sims); blown = np.zeros(n_sims, bool)
    first_pay = np.full(n_sims, np.nan)
    for s in range(n_sims):
        idx = np.concatenate([np.arange(st, st + 5) % n for st in rng.integers(0, n, HORIZON // 5 + 2)])[:HORIZON]
        bal, peak_close, best_since, prof_since, locked, last_pay = START, START, 0.0, 0.0, False, 0
        for d, i in enumerate(idx, 1):
            p = max(pnl[i], -dll) if dll else pnl[i]
            bal += p
            floor = START + 100 if locked else peak_close - DD
            if bal <= floor:
                blown[s] = True
                break
            peak_close = max(peak_close, bal)
            locked = locked or peak_close >= LOCK_AT
            best_since = max(best_since, p); prof_since += p
            cons_ok = not consistency or (prof_since > 0 and best_since <= consistency * prof_since)
            if (locked and d - last_pay >= PAYOUT_EVERY and bal > BUFFER_TOP and cons_ok
                    and prof_since >= min_profit):
                amt = bal - BUFFER_TOP
                paid[s] += amt * SPLIT
                bal -= amt
                if np.isnan(first_pay[s]):
                    first_pay[s] = d
                best_since, prof_since, last_pay = 0.0, 0.0, d
        alive_days[s] = d
    return dict(retiro_medio=round(paid.mean()), retiro_mediana=round(np.median(paid)),
                p_algun_retiro=round((paid > 0).mean() * 100, 1),
                p_cuenta_quemada_1a=round(blown.mean() * 100, 1),
                dias_1er_retiro=None if np.isnan(first_pay).all() else float(np.nanmedian(first_pay)))


if __name__ == "__main__":
    rng = np.random.default_rng(1)
    rows = []
    for risk in [150, 200, 300, 400]:
        d = strategy_daily(risk)
        ne = rng.permutation(d - d.mean())
        for cons in [0, 0.4, 0.5]:
            for dll in [1200, 0]:
                a, b = funded(d, dll, cons), funded(ne, dll, cons)
                rows.append(dict(riesgo=risk, consist=cons or "no", dll=dll or "OFF", **a,
                                 azar_retiro_medio=b["retiro_medio"]))
    df = pd.DataFrame(rows)
    print(df.to_string(index=False))
    df.to_csv(Path(__file__).resolve().parent / "results" / "lucid_funded.csv", index=False)
