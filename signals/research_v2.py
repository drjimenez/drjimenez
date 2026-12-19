"""Variantes de entrada y stop que mantienen el sesgo diario (cierre previo vs SMA20) en MNQ.

Motivo: el sesgo acierta la dirección a menudo, pero el stop en el punto medio del rango de apertura
(5 min) es muy ajustado y los retrocesos normales lo tocan. Se prueban stops más amplios, entradas en
retroceso y stops por rango diario medio (ADR). Misma metodología: elegir con 2022-2024, validar 2025-2026.
Todas las variantes salen a las 15:55 ET o en el stop. Si una vela toca stop y entrada límite a la vez,
cuenta lo peor (stop).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research as rs  # noqa: E402

A = "MNQ"
CFG = rs.ASSETS[A]
COST = CFG["cost_pts"]
TICK = CFG["tick"]


def context(sess):
    days = sorted(sess)
    close = pd.Series({d: sess[d]["close"].iloc[-1] for d in days})
    rng = pd.Series({d: sess[d]["high"].max() - sess[d]["low"].min() for d in days})
    sma = close.rolling(20).mean().shift(1)
    pc = close.shift(1)
    bias = np.sign(pc - sma)
    adr = rng.rolling(14).mean().shift(1)
    return days, bias, adr


def bias_accuracy(sess):
    days, bias, _ = context(sess)
    rows = []
    for d in days:
        if np.isnan(bias[d]) or bias[d] == 0:
            continue
        b = sess[d]
        move = b["close"].iloc[-1] - b["open"].iloc[0]
        rows.append(dict(day=d, ok=np.sign(move) == bias[d]))
    df = pd.DataFrame(rows)
    df["oos"] = df.day >= rs.SPLIT
    return df.groupby("oos").ok.mean().round(3).to_dict()


def variant(sess, entry="breakout", stop="mid", k=0.3, or_n=5, last_entry="11:30"):
    """entry: breakout (cierre fuera del rango) | pullback (tras la ruptura, límite en el borde del rango)
             | open (a las 9:35 en la dirección del sesgo)
       stop: mid | opposite | adr (k·ADR desde la entrada)"""
    days, bias, adr = context(sess)
    le = pd.Timestamp("2000-01-01 " + last_entry).time()
    out = []
    for d in days:
        if np.isnan(bias[d]) or bias[d] == 0 or np.isnan(adr[d]):
            continue
        side = int(bias[d])
        b = sess[d]
        if len(b) < or_n + 5:
            continue
        hi, lo = b["high"].iloc[:or_n].max(), b["low"].iloc[:or_n].min()
        h, l, c, o = (b[x].to_numpy() for x in ("high", "low", "close", "open"))
        times = b.index.time
        ei = ep = None
        if entry == "open":
            ei, ep = or_n - 1, c[or_n - 1]
        else:
            brk = None
            for i in range(or_n, len(b)):
                if times[i] > le:
                    break
                if (side == 1 and c[i] > hi) or (side == -1 and c[i] < lo):
                    brk = i
                    break
            if brk is None:
                continue
            if entry == "breakout":
                ei, ep = brk, c[brk]
            else:  # pullback: límite en el borde roto, exige que el precio lo atraviese 1 tick
                edge = hi if side == 1 else lo
                for j in range(brk + 1, len(b)):
                    if times[j] > le:
                        break
                    if (side == 1 and l[j] <= edge - TICK) or (side == -1 and h[j] >= edge + TICK):
                        ei, ep = j, edge
                        break
                if ei is None:
                    continue
        if stop == "mid":
            sp = (hi + lo) / 2
        elif stop == "opposite":
            sp = lo if side == 1 else hi
        else:
            sp = ep - side * k * adr[d]
        if side * (ep - sp) < 8 * TICK:
            continue
        # en la entrada por retroceso, la propia vela de entrada puede tocar el stop
        start = ei if entry == "pullback" else ei + 1
        xp, xi, why = rs._walk(b, start, side, ep, sp, None, COST)
        out.append(rs._mk(d, b, side, ei, ep, sp, xp, xi, why, COST))
    return out


GRID = [dict(entry=e, stop=s, k=k) for e in ("breakout", "pullback", "open")
        for s, k in [("mid", 0), ("opposite", 0), ("adr", 0.2), ("adr", 0.3), ("adr", 0.4), ("adr", 0.5)]]


def daily_usd(trades, days, risk):
    p = pd.Series(0.0, index=[str(d.date()) for d in days])
    for t in trades:
        k = min(int(risk // ((t.risk_pts + COST) * CFG["point_value"])), 40)
        p[t.day] = t.pnl_pts * CFG["point_value"] * k
    return p.to_numpy()


if __name__ == "__main__":
    import funded_sim as f
    import prop_sim as ps

    sess = rs.load_sessions(A)
    days = sorted(sess)
    print("Acierto del sesgo diario (cierre vs apertura de la sesión):", bias_accuracy(sess))
    rows = []
    for p in GRID:
        tr = variant(sess, **p)
        i, o = rs.split(tr)
        mi, mo = rs.metrics(i, CFG["point_value"]), rs.metrics(o, CFG["point_value"])
        rows.append(dict(**p, n_is=mi["n"], win_is=mi["win"], exp_is=mi["exp_r"], t_is=mi["t_stat"],
                         n_oos=mo["n"], win_oos=mo["win"], exp_oos=mo["exp_r"], t_oos=mo["t_stat"],
                         pf_oos=mo["pf"], maxdd_oos=mo["maxdd_r"]))
    g = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    print(g.to_string(index=False))
    g.to_csv(HERE / "results" / "v2_grid.csv", index=False)

    # Embudo Lucid Pro para las 3 mejores variantes in-sample (por t-stat) + la actual
    rules = {**json.loads((HERE / "prop_rules.json").read_text()), "consistency": 0, "min_days": 1}
    f.PAYOUT_EVERY, f.BUFFER_TOP = 3, 52100
    cand = g.sort_values("t_is", ascending=False).head(3).to_dict("records")
    cand.append(dict(entry="breakout", stop="mid", k=0))
    rng = np.random.default_rng(1)
    fun = []
    for c in cand:
        p = dict(entry=c["entry"], stop=c["stop"], k=c["k"])
        tr = variant(sess, **p)
        for risk in (200, 300):
            d = daily_usd(tr, days, risk)
            ne = rng.permutation(d - d.mean())
            ev, ev0 = ps.simulate(d, rules, 1, n_sims=6000), ps.simulate(ne, rules, 1, n_sims=6000)
            fu = f.funded(d, 1200, 0.4, n_sims=5000, min_profit=500)
            fu0 = f.funded(ne, 1200, 0.4, n_sims=5000, min_profit=500)
            fun.append(dict(**p, riesgo=risk, aprueba=ev["pass_prob"], dias=ev["median_days"],
                            cobra_fondeada=fu["p_algun_retiro"], retiro_medio=fu["retiro_medio"],
                            ev_intento=round(ev["pass_prob"] / 100 * fu["retiro_medio"] - 126),
                            ev_azar=round(ev0["pass_prob"] / 100 * fu0["retiro_medio"] - 126)))
    fd = pd.DataFrame(fun)
    print(fd.to_string(index=False))
    fd.to_csv(HERE / "results" / "v2_lucid_pro.csv", index=False)


def reentry(sess, max_entries=2, last_entry="11:30", or_n=5):
    """ORB actual (stop en el punto medio, salida 15:55) pero, si salta el stop, permite volver a entrar
    en la siguiente ruptura a favor del sesgo (cierre otra vez fuera del rango) hasta max_entries por día."""
    days, bias, _ = context(sess)
    le = pd.Timestamp("2000-01-01 " + last_entry).time()
    out = []
    for d in days:
        if np.isnan(bias[d]) or bias[d] == 0:
            continue
        side, b = int(bias[d]), sess[d]
        if len(b) < or_n + 5:
            continue
        hi, lo = b["high"].iloc[:or_n].max(), b["low"].iloc[:or_n].min()
        sp = (hi + lo) / 2
        c, times = b["close"].to_numpy(), b.index.time
        if abs(hi - lo) / 2 < 8 * TICK:
            continue
        i, n = or_n, 0
        while i < len(b) and n < max_entries and times[i] <= le:
            if (side == 1 and c[i] > hi) or (side == -1 and c[i] < lo):
                xp, xi, why = rs._walk(b, i + 1, side, c[i], sp, None, COST)
                t = rs._mk(d, b, side, i, c[i], sp, xp, xi, why, COST)
                out.append(t)
                n += 1
                if why != "SL":
                    break
                i = xi + 1
                continue
            i += 1
    return out


def daily_usd_multi(trades, days, risk):
    p = pd.Series(0.0, index=[str(d.date()) for d in days])
    for t in trades:
        k = min(int(risk // ((t.risk_pts + COST) * CFG["point_value"])), 40)
        p[t.day] += t.pnl_pts * CFG["point_value"] * k
    return p.to_numpy()
