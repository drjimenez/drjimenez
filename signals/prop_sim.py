"""Validación año a año de la estrategia elegida y simulación Monte Carlo de una evaluación de prop firm.

Las reglas de la cuenta están en signals/prop_rules.json. LOS VALORES DE EJEMPLO DEBEN SUSTITUIRSE por
las reglas vigentes de la cuenta de Lucid que vayas a usar (cambian con frecuencia).

La simulación remuestrea días de trading reales (bootstrap por bloques de 5 días para conservar
rachas) y aplica: objetivo de beneficio, drawdown máximo (EOD trailing o estático), límite de pérdida
diaria, regla de consistencia y número mínimo de días.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research as rs  # noqa: E402

HERE = Path(__file__).resolve().parent
STRATEGY = dict(asset="MNQ", n=5, rr=0, stop_mode="mid", trend_filter=True)


def yearly(trades, pv):
    df = pd.DataFrame([t.__dict__ for t in trades])
    df["year"] = df.day.str[:4]
    out = {}
    for y, g in df.groupby("year"):
        r = g.r.to_numpy()
        out[y] = dict(n=len(r), win=round((r > 0).mean() * 100, 1), exp_r=round(r.mean(), 3),
                      total_r=round(r.sum(), 1), usd_per_micro=round(g.pnl_pts.sum() * pv))
    return out


def simulate(daily_pnl_per_contract: np.ndarray, rules: dict, contracts: int, n_sims=20000, seed=7):
    rng = np.random.default_rng(seed)
    pnl = daily_pnl_per_contract * contracts
    n = len(pnl)
    max_days = rules["max_days"]
    passed = np.zeros(n_sims, bool)
    days_needed = np.full(n_sims, np.nan)
    for s in range(n_sims):
        # bootstrap por bloques de 5 días
        idx = np.concatenate([np.arange(st, st + 5) % n for st in rng.integers(0, n, max_days // 5 + 2)])[:max_days]
        bal, peak, best_day, total = 0.0, 0.0, 0.0, 0.0
        for d, i in enumerate(idx, 1):
            p = pnl[i]
            if rules.get("daily_loss_limit"):
                p = max(p, -rules["daily_loss_limit"])  # la plataforma te saca al tocarlo
            bal += p
            best_day = max(best_day, p)
            floor = (peak if rules["drawdown_type"] == "eod_trailing" else 0) - rules["max_drawdown"]
            if rules["drawdown_type"] == "eod_trailing":
                floor = min(floor, rules.get("trail_lock", np.inf))
            if bal <= floor:
                break
            peak = max(peak, bal)
            cons_ok = (not rules.get("consistency")) or best_day <= rules["consistency"] * bal
            if bal >= rules["profit_target"] and d >= rules.get("min_days", 1) and cons_ok:
                passed[s], days_needed[s] = True, d
                break
    return dict(contracts=contracts, pass_prob=round(passed.mean() * 100, 1),
                median_days=None if not passed.any() else float(np.nanmedian(days_needed)),
                p_within_15_days=round((days_needed <= 15).mean() * 100, 1))


def main():
    rules = json.loads((HERE / "prop_rules.json").read_text())
    cfg = rs.ASSETS[STRATEGY["asset"]]
    sess = rs.load_sessions(STRATEGY["asset"])
    params = {k: v for k, v in STRATEGY.items() if k != "asset"}
    trades = rs.orb(sess, STRATEGY["asset"], **params)
    report = dict(strategy=STRATEGY, full=rs.metrics(trades, cfg["point_value"]),
                  yearly=yearly(trades, cfg["point_value"]))
    # P&L diario por micro contrato en USD, incluidos los días sin señal (0)
    by_day = pd.Series({t.day: t.pnl_pts * cfg["point_value"] for t in trades})
    all_days = pd.Series(0.0, index=[str(d.date()) for d in sorted(sess)])
    all_days.update(by_day)
    daily = all_days.to_numpy()
    report["daily_usd_per_micro"] = dict(mean=round(daily.mean(), 2), std=round(daily.std(), 2),
                                        worst=round(daily.min(), 2), best=round(daily.max(), 2))
    # Referencia: el mismo número de días con P&L aleatorio sin ventaja (media 0, misma volatilidad)
    rng = np.random.default_rng(1)
    noedge = rng.permutation(daily - daily.mean())
    report["prop_sim_fixed_contracts"] = []
    for c in rules["contracts_to_test"]:
        a = simulate(daily, rules, c)
        a["pass_prob_without_edge"] = simulate(noedge, rules, c)["pass_prob"]
        report["prop_sim_fixed_contracts"].append(a)
    # Tamaño por riesgo fijo en USD: contratos = floor(riesgo / (distancia_stop · valor_punto))
    report["prop_sim_fixed_risk"] = []
    for risk in rules["risk_usd_to_test"]:
        pnl = pd.Series(0.0, index=all_days.index)
        for t in trades:
            k = int(risk // ((t.risk_pts + cfg["cost_pts"]) * cfg["point_value"]))
            k = min(k, rules.get("max_micros", 50))
            pnl[t.day] = t.pnl_pts * cfg["point_value"] * k
        d = pnl.to_numpy()
        a = simulate(d, rules, 1)
        a.pop("contracts")
        a["risk_usd"] = risk
        a["daily_mean_usd"] = round(d.mean(), 1)
        a["pass_prob_without_edge"] = simulate(rng.permutation(d - d.mean()), rules, 1)["pass_prob"]
        report["prop_sim_fixed_risk"].append(a)
    (HERE / "results" / "strategy_report.json").write_text(json.dumps(report, indent=2, default=float))
    print(json.dumps(report, indent=2, default=float))


if __name__ == "__main__":
    main()
