"""
protected_swing_test.py — ¿Mejora el modelo si se copian los "protected swings" del vídeo de TTrades?

Concepto (vídeo "Protected Swings"):
  * Protected low (alcista): (a) se barre un mínimo de corto plazo, o (b) el precio entra en un FVG
    alcista; se toma el mínimo resultante y la serie de velas bajistas que lo formó; cuando una vela
    cierra por encima de la apertura de esa serie, el mínimo queda "protegido" (invalidación).
    Protected high: simétrico.
  * Uso operativo del vídeo: con el sesgo a favor, vender/comprar al confirmarse un nuevo protected
    swing, stop en el swing protegido y objetivo 2R. Se pueden encadenar continuaciones.

Se comparan, con los mismos datos, costes y gestión de riesgo que el backtest principal:
  BASE      -> resultado de ttfm_engine (CISD en C3 tras el sweep de C2, TP = extremo de C2)
  PS_SESGO  -> entradas en cada protected swing a favor del sesgo C2→C3, SL en el swing, TP 2R
  PS_SESGO_C2 -> igual, pero TP = extremo opuesto de C2 (objetivo de liquidez del modelo)
  PS_LIBRE  -> todos los protected swings sin filtro de sesgo, TP 2R (referencia)

Uso:  python3 backtest/protected_swing_test.py
"""
from __future__ import annotations

import json
import os
import sys
import warnings
from dataclasses import replace

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import data_loader as dl  # noqa: E402
import ttfm_engine as eng  # noqa: E402
import run_backtest as rb  # noqa: E402

warnings.filterwarnings("ignore")


# ----------------------------------------------------------------------------- detección
def protected_swings(o, h, l, c, piv=1, max_age=48, use_fvg=True):
    """Devuelve una lista de eventos (i, dir, swing) en la vela i de confirmación.

    Misma lógica que el bloque "Protected swings" de pine/ttfm_indicator_visual.pine.
    """
    n = len(c)
    ev = []
    sw_h = sw_l = np.nan               # último swing high/low aún sin barrer
    run_bear_open = run_bull_open = np.nan
    fvg_bull, fvg_bear = [], []        # [top, bot] activos
    cand = {1: None, -1: None}         # candidato: dict(ext, lvl, age)
    for i in range(n):
        is_bear, is_bull = c[i] < o[i], c[i] > o[i]
        if i > 0:
            if is_bear and not c[i - 1] < o[i - 1]:
                run_bear_open = o[i]
            if is_bull and not c[i - 1] > o[i - 1]:
                run_bull_open = o[i]
        else:
            run_bear_open = o[i] if is_bear else np.nan
            run_bull_open = o[i] if is_bull else np.nan
        # pivotes confirmados (vela i-piv)
        k = i - piv
        if k - piv >= 0:
            if all(h[k] > h[k - j] for j in range(1, piv + 1)) and all(h[k] > h[k + j] for j in range(1, piv + 1)):
                sw_h = h[k]
            if all(l[k] < l[k - j] for j in range(1, piv + 1)) and all(l[k] < l[k + j] for j in range(1, piv + 1)):
                sw_l = l[k]
        # puntos de interés: sweep del swing o entrada en un FVG
        arm_bull = not np.isnan(sw_l) and l[i] < sw_l
        arm_bear = not np.isnan(sw_h) and h[i] > sw_h
        if arm_bull:
            sw_l = np.nan
        if arm_bear:
            sw_h = np.nan
        if use_fvg:
            for z in fvg_bull:
                if l[i] <= z[0]:
                    arm_bull = True
            for z in fvg_bear:
                if h[i] >= z[1]:
                    arm_bear = True
            fvg_bull = [z for z in fvg_bull if l[i] > z[1]]
            fvg_bear = [z for z in fvg_bear if h[i] < z[0]]
            if i >= 2 and l[i] > h[i - 2]:
                fvg_bull = (fvg_bull + [[l[i], h[i - 2]]])[-10:]
            if i >= 2 and h[i] < l[i - 2]:
                fvg_bear = (fvg_bear + [[l[i - 2], h[i]]])[-10:]
        for d, arm in ((1, arm_bull), (-1, arm_bear)):
            cd = cand[d]
            if arm and cd is None:
                cd = cand[d] = dict(ext=l[i] if d == 1 else h[i], lvl=np.nan, age=0)
                cd["lvl"] = (run_bear_open if d == 1 else run_bull_open)
                if (d == 1 and not is_bear and np.isnan(cd["lvl"])) or (d == -1 and not is_bull and np.isnan(cd["lvl"])):
                    cd["lvl"] = o[i]
            if cd is None:
                continue
            cd["age"] += 1
            new_ext = (l[i] < cd["ext"]) if d == 1 else (h[i] > cd["ext"])
            if new_ext:
                cd["ext"] = l[i] if d == 1 else h[i]
                run = run_bear_open if d == 1 else run_bull_open
                if not np.isnan(run):
                    cd["lvl"] = run
                cd["age"] = 1
            if not np.isnan(cd["lvl"]) and ((d == 1 and c[i] > cd["lvl"]) or (d == -1 and c[i] < cd["lvl"])):
                ev.append((i, d, cd["ext"]))
                cand[d] = None
            elif cd["age"] > max_age:
                cand[d] = None
    return ev


def htf_bias(ltf: pd.DataFrame, htf_rule: str):
    """Sesgo C3 por vela LTF (+1/-1/0) y extremos de C2, igual que ttfm_engine (invalidación incluida)."""
    t = ltf.index
    o, h, l, c = (ltf[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    hid = t.floor(htf_rule).asi8
    n = len(t)
    bias = np.zeros(n, int)
    c2h = np.full(n, np.nan)
    c2l = np.full(n, np.nan)
    cur = None
    started = False
    c1 = c2 = None
    d = 0
    for i in range(n):
        if cur is None or hid[i] != cur[4]:
            if cur is not None:
                if started:
                    c1, c2 = c2, cur
                started = True
            cur = [o[i], h[i], l[i], c[i], hid[i]]
            d = 0
            if c1 is not None and c2 is not None:
                bull = c2[2] < c1[2] and c2[3] > c1[2]
                bear = c2[1] > c1[1] and c2[3] < c1[1]
                if bull != bear:
                    d = 1 if bull else -1
        else:
            cur[1] = max(cur[1], h[i]); cur[2] = min(cur[2], l[i]); cur[3] = c[i]
        if d == 1 and l[i] < c2[2]:
            d = 0
        if d == -1 and h[i] > c2[1]:
            d = 0
        bias[i] = d
        if c2 is not None:
            c2h[i], c2l[i] = c2[1], c2[2]
    return bias, c2h, c2l


# ----------------------------------------------------------------------------- simulación
def simulate(ltf, signals, p: eng.Params, symbol=""):
    """signals: dict i -> (dir, sl, tp). Entrada al cierre de i; misma gestión que ttfm_engine."""
    t = ltf.index
    dt = (t[1:] - t[:-1]).min()
    o, h, l, c = (ltf[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    t0 = pd.Timestamp(p.start, tz="UTC")
    t1 = pd.Timestamp(p.end, tz="UTC")
    cash, pos, trades = p.initial_capital, None, []
    eq = np.empty(len(t))

    def close(i, px, why):
        nonlocal cash, pos
        d = pos["dir"]
        fill = px * (1 - d * p.slippage)
        comm = p.commission * pos["qty"] * fill
        cash += d * pos["qty"] * (fill - pos["fill"]) - comm
        pnl = d * pos["qty"] * (fill - pos["fill"]) - comm - pos["comm_in"]
        trades.append(dict(symbol=symbol, direction="long" if d == 1 else "short", entry_time=pos["t"],
                           exit_time=t[i] + dt, exit_reason=why, pnl=pnl, planned_rr=pos["rr"],
                           r_multiple=pnl / pos["risk"], stop_pct=pos["stop_pct"]))
        pos = None

    for i in range(len(t)):
        if pos is not None and i > pos["i"]:
            d, sl, tp = pos["dir"], pos["sl"], pos["tp"]
            if d == 1:
                if o[i] <= sl: close(i, o[i], "SL_gap")
                elif l[i] <= sl: close(i, sl, "SL")
                elif o[i] >= tp: close(i, o[i], "TP_gap")
                elif h[i] >= tp: close(i, tp, "TP")
            else:
                if o[i] >= sl: close(i, o[i], "SL_gap")
                elif h[i] >= sl: close(i, sl, "SL")
                elif o[i] <= tp: close(i, o[i], "TP_gap")
                elif l[i] <= tp: close(i, tp, "TP")
        if pos is None and i in signals and t0 <= t[i] <= t1:
            d, sl, tp = signals[i]
            entry = c[i]
            dist = d * (entry - sl)
            if dist > 0 and d * (tp - entry) > 0:
                risk = cash * p.risk
                qty = min(risk / dist, p.maxLeverage * cash / entry)
                fill = entry * (1 + d * p.slippage)
                comm_in = p.commission * qty * fill
                cash -= comm_in
                pos = dict(dir=d, i=i, qty=qty, fill=fill, sl=sl, tp=tp, comm_in=comm_in, risk=risk,
                           rr=d * (tp - entry) / dist, t=t[i] + dt, stop_pct=dist / entry * 100)
        eq[i] = cash + (pos["dir"] * pos["qty"] * (c[i] - pos["fill"]) if pos else 0.0)
    if pos is not None:
        close(len(t) - 1, c[-1], "EOD")
        eq[-1] = cash
    return pd.DataFrame(trades), pd.Series(eq, index=t + dt, name=symbol)


def build_signals(ltf, htf_rule, p, mode, piv, rr_target=2.0):
    o, h, l, c = (ltf[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    atr = eng.atr_rma(h, l, c, p.atrLen)
    bias, c2h, c2l = htf_bias(ltf, htf_rule)
    sig = {}
    for i, d, ext in protected_swings(o, h, l, c, piv=piv):
        if np.isnan(atr[i]):
            continue
        if mode != "PS_LIBRE" and bias[i] != d:
            continue
        sl = ext - d * p.slBufferATR * atr[i]
        risk = d * (c[i] - sl)
        if risk <= 0:
            continue
        if mode == "PS_SESGO_C2":
            tp = c2h[i] if d == 1 else c2l[i]
            if np.isnan(tp) or d * (tp - c[i]) / risk < p.minRR:
                continue
        else:
            tp = c[i] + d * rr_target * risk
        sig[i] = (d, sl, tp)
    return sig


def evaluate(data, profile, mode, p, piv=1):
    htf_rule, ltf_rule = eng.PROFILES[profile]
    trades, curves = [], {}
    for sym, df15 in data.items():
        ltf = rb.ltf_frame(df15, ltf_rule)
        if mode == "BASE":
            tr, eq, _ = eng.run(ltf, htf_rule, p, symbol=sym, check=False)
            if not tr.empty:
                tr["stop_pct"] = (tr.entry_price - tr.sl).abs() / tr.entry_price * 100
        else:
            tr, eq = simulate(ltf, build_signals(ltf, htf_rule, p, mode, piv), p, sym)
        if not tr.empty:
            tr["asset_class"] = dl.UNIVERSE[sym][1]
            trades.append(tr)
        curves[sym] = eq
    tr = pd.concat(trades, ignore_index=True) if trades else pd.DataFrame()
    st = rb.trade_stats(tr)
    st.update(rb.equity_stats(rb.portfolio(curves, p.initial_capital), p.initial_capital))
    st["median_stop_pct"] = float(tr.stop_pct.median()) if len(tr) else np.nan
    by_class = {}
    for cls in rb.CLASSES:
        syms = [s for s in curves if dl.UNIVERSE[s][1] == cls]
        sub = tr[tr.asset_class == cls] if len(tr) else tr
        by_class[cls] = dict(trades=len(sub), expectancy_R=float(sub.r_multiple.mean()) if len(sub) else np.nan,
                             return_pct=rb.equity_stats(rb.portfolio({s: curves[s] for s in syms}, p.initial_capital),
                                                        p.initial_capital)["return_pct"])
    return st, by_class


def main():
    data = {s: d for s, d in dl.load_all(verbose=False).items() if not d.empty}
    base = rb.BASE
    rows, classes = [], []
    for prof in eng.PROFILES:
        for mode, piv in (("BASE", 1), ("PS_SESGO", 1), ("PS_SESGO", 2), ("PS_SESGO_C2", 1), ("PS_LIBRE", 1)):
            for costs in (True, False):
                p = base if costs else replace(base, commission=0.0, slippage=0.0)
                st, bc = evaluate(data, prof, mode, p, piv)
                name = mode if mode == "BASE" else f"{mode} (swing {piv})"
                rows.append(dict(perfil=prof, variante=name, costes=costs, **st))
                if costs:
                    for cls, v in bc.items():
                        classes.append(dict(perfil=prof, variante=name, clase=cls, **v))
                print(f"{prof:16s} {name:22s} costes={costs!s:5s} trades={st['trades']:5d} "
                      f"win={st['win_rate_pct']:5.1f}% expR={st['expectancy_R']:+.3f} "
                      f"ret={st['return_pct']:+7.2f}% dd={st['max_dd_pct']:6.2f}% stop={st['median_stop_pct']:.3f}%")
    df = pd.DataFrame(rows)
    out = os.path.join(rb.RES, "protected_swings_comparison.csv")
    df.to_csv(out, index=False, float_format="%.4f")
    pd.DataFrame(classes).to_csv(os.path.join(rb.RES, "protected_swings_by_class.csv"), index=False,
                                 float_format="%.4f")
    print("\nGuardado en", out)


if __name__ == "__main__":
    main()
