"""Hipótesis del usuario: ruptura del rango de los primeros 15-25 min, retroceso al 50 % y entrada en el
0,375 de Fibonacci a favor de la ruptura, stop justo más allá del 0,5, objetivo 2R.

Fibonacci medido desde el extremo roto (0) hasta el extremo opuesto (1). Para una ruptura alcista:
nivel(x) = máximo - x·rango. Entrada = orden stop en nivel(0,375) después de haber tocado nivel(0,5).
Se cancela si antes de entrar el precio rompe el extremo opuesto o pasa la hora límite.
Supuestos conservadores: si la vela de entrada toca también el stop, cuenta como pérdida; si una vela
toca stop y objetivo, cuenta el stop. Costes de micro futuros (comisión + 1 tick por lado).
Selección con 2022-2024 y validación en 2025-2026.
"""
from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research as rs  # noqa: E402


def bias_series(sess):
    days = sorted(sess)
    close = pd.Series({d: sess[d]["close"].iloc[-1] for d in days})
    return np.sign(close.shift(1) - close.rolling(20).mean().shift(1))


def run(sess, asset, n=15, brk="close", stop_lvl=0.5, stop_buf_ticks=1, rr=2.0, use_bias=False,
        last_entry="12:00", entry_lvl=0.375, stats=None, intrabar="conservative"):
    cfg = rs.ASSETS[asset]
    tick, cost = cfg["tick"], cfg["cost_pts"]
    bias = bias_series(sess)
    le = pd.Timestamp("2000-01-01 " + last_entry).time()
    out = []
    for d in sorted(sess):
        b = sess[d]
        if len(b) < n + 30:
            continue
        hi, lo = b["high"].iloc[:n].max(), b["low"].iloc[:n].min()
        R = hi - lo
        if R < 16 * tick:
            continue
        o, h, l, c = (b[x].to_numpy() for x in ("open", "high", "low", "close"))
        tm = b.index.time
        # 1) primera ruptura
        k = side = None
        for i in range(n, len(b)):
            if tm[i] > le:
                break
            up = c[i] > hi if brk == "close" else h[i] > hi
            dn = c[i] < lo if brk == "close" else l[i] < lo
            if up or dn:
                k, side = i, (1 if up else -1)
                break
        if k is None:
            continue
        if stats is not None:
            stats["breakouts"] += 1
        edge, far = (hi, lo) if side == 1 else (lo, hi)
        lvl = lambda x: edge - side * x * R  # noqa: E731
        mid, trig = lvl(0.5), lvl(entry_lvl)
        stop = lvl(stop_lvl) - side * stop_buf_ticks * tick
        # 2) retroceso al 50 % (sin romper el extremo opuesto)
        j = None
        for m in range(k + 1, len(b)):
            broke_far = (l[m] < far) if side == 1 else (h[m] > far)
            touched = (l[m] <= mid) if side == 1 else (h[m] >= mid)
            if touched:
                j = m
                break
            if broke_far:
                break
        if j is None:
            continue
        if stats is not None:
            stats["retrace50"] += 1
            # ¿vuelve a salir por el mismo extremo antes del cierre (sin romper antes el opuesto)?
            for m in range(j + 1, len(b)):
                if (side == 1 and l[m] < far) or (side == -1 and h[m] > far):
                    break
                if (side == 1 and c[m] > hi) or (side == -1 and c[m] < lo):
                    stats["rebreak"] += 1
                    break
        if (side == 1 and l[j] < far) or (side == -1 and h[j] > far):
            continue
        if use_bias and bias[d] != side:
            continue
        # 3) entrada en el 0,375 (vela posterior al toque del 50 %)
        e = None
        for m in range(j + 1, len(b)):
            if tm[m] > le:
                break
            if (side == 1 and l[m] < far) or (side == -1 and h[m] > far):
                break
            if (side == 1 and h[m] >= trig) or (side == -1 and l[m] <= trig):
                e = m
                break
        if e is None:
            continue
        ep = max(trig, o[e]) if side == 1 else min(trig, o[e])
        risk = side * (ep - stop)
        if risk < 4 * tick:
            continue
        tgt = ep + side * rr * risk
        if stats is not None:
            stats["entries"] += 1
        hit_stop = (side == 1 and l[e] <= stop) or (side == -1 and h[e] >= stop)
        hit_tgt = (side == 1 and h[e] >= tgt) or (side == -1 and l[e] <= tgt)
        res = None
        if intrabar == "conservative":
            if hit_stop:
                res = (stop, e, "SL")
        else:
            # Orden típico dentro de la vela: alcista O→L→H→C, bajista O→H→L→C.
            gap_fill = (side == 1 and o[e] >= trig) or (side == -1 and o[e] <= trig)
            bull = c[e] >= o[e]
            # ¿el extremo en contra llega DESPUÉS del relleno?
            adverse_after = gap_fill or (side == 1 and not bull) or (side == -1 and bull)
            if adverse_after and hit_stop:
                fav_first = hit_tgt and not gap_fill  # el extremo favorable llegó antes que el adverso
                res = (tgt, e, "TP") if fav_first else (stop, e, "SL")
            elif hit_tgt:
                res = (tgt, e, "TP")
            elif (side == 1 and c[e] <= stop) or (side == -1 and c[e] >= stop):
                res = (stop, e, "SL")
        if res:
            xp, xi, why = res
        else:
            xp, xi, why = rs._walk(b, e + 1, side, ep, stop, tgt, cost)
        out.append(rs._mk(d, b, side, e, ep, stop, xp, xi, why, cost))
    return out


GRID = dict(n=[15, 20, 25], brk=["close", "touch"],
            stop=[(0.5, 1), (0.55, 0), (0.618, 0)], use_bias=[False, True])


if __name__ == "__main__":
    import funded_sim as f
    import prop_sim as ps

    pd.set_option("display.width", 230)
    rows, keep = [], {}
    for asset in ("MNQ", "MES"):
        sess = rs.load_sessions(asset)
        st = dict(breakouts=0, retrace50=0, rebreak=0, entries=0)
        run(sess, asset, n=15, stats=st)
        print(f"\n{asset} (rango 15 min, ruptura por cierre, hasta 12:00 ET): {st['breakouts']} rupturas | "
              f"retrocede al 50 %: {st['retrace50'] / st['breakouts']:.0%} | "
              f"y vuelve a romper el mismo extremo: {st['rebreak'] / max(st['retrace50'], 1):.0%} | "
              f"llega al 0,375 (entrada): {st['entries'] / max(st['retrace50'], 1):.0%} de los retrocesos")
        for n, brk, (sl, buf), ub in itertools.product(*GRID.values()):
            tr = run(sess, asset, n=n, brk=brk, stop_lvl=sl, stop_buf_ticks=buf, use_bias=ub)
            i, o = rs.split(tr)
            pv = rs.ASSETS[asset]["point_value"]
            mi, mo = rs.metrics(i, pv), rs.metrics(o, pv)
            key = (asset, n, brk, sl, ub)
            keep[key] = tr
            rows.append(dict(activo=asset, rango_min=n, ruptura=brk, stop=sl, sesgo=ub,
                             n_is=mi.get("n"), win_is=mi.get("win"), exp_is=mi.get("exp_r"), t_is=mi.get("t_stat"),
                             n_oos=mo.get("n"), win_oos=mo.get("win"), exp_oos=mo.get("exp_r"),
                             t_oos=mo.get("t_stat"), pf_oos=mo.get("pf")))
    g = pd.DataFrame(rows)
    print("\n", g.to_string(index=False))
    g.to_csv(HERE / "results" / "fib_grid.csv", index=False)

    # Embudo Lucid Pro (evaluación sin consistencia; fondeada con consistencia 40 %, $500 mínimo, 3 días)
    rules = {**json.loads((HERE / "prop_rules.json").read_text()), "consistency": 0, "min_days": 1}
    f.PAYOUT_EVERY, f.BUFFER_TOP = 3, 52100
    best = g[g.n_is >= 100].sort_values("t_is", ascending=False).head(4)
    rng = np.random.default_rng(1)
    fun = []
    for _, r in best.iterrows():
        key = (r.activo, r.rango_min, r.ruptura, r.stop, r.sesgo)
        tr, cfg = keep[key], rs.ASSETS[r.activo]
        days = [str(d.date()) for d in sorted(rs.load_sessions(r.activo))]
        for risk in (200, 300):
            p = pd.Series(0.0, index=days)
            for t in tr:
                kq = min(int(risk // ((t.risk_pts + cfg["cost_pts"]) * cfg["point_value"])), 40)
                p[t.day] = t.pnl_pts * cfg["point_value"] * kq
            d = p.to_numpy()
            ne = rng.permutation(d - d.mean())
            ev, ev0 = ps.simulate(d, rules, 1, n_sims=6000), ps.simulate(ne, rules, 1, n_sims=6000)
            fu = f.funded(d, 1200, 0.4, n_sims=5000, min_profit=500)
            fu0 = f.funded(ne, 1200, 0.4, n_sims=5000, min_profit=500)
            fun.append(dict(activo=r.activo, rango=r.rango_min, ruptura=r.ruptura, stop=r.stop, sesgo=r.sesgo,
                            riesgo=risk, aprueba=ev["pass_prob"], dias=ev["median_days"],
                            cobra=fu["p_algun_retiro"], retiro=fu["retiro_medio"],
                            ev_intento=round(ev["pass_prob"] / 100 * fu["retiro_medio"] - 126),
                            ev_azar=round(ev0["pass_prob"] / 100 * fu0["retiro_medio"] - 126)))
    fd = pd.DataFrame(fun)
    print("\n", fd.to_string(index=False))
    fd.to_csv(HERE / "results" / "fib_lucid_pro.csv", index=False)


def run_rebreak(sess, asset, n=15, rr=2.0, use_bias=False, last_entry="12:00", stats=None):
    """Variante 2: primera ruptura (cierre fuera del rango) -> retroceso que toca el 0,5 sin romper el
    extremo opuesto -> ENTRADA al cierre de la vela que vuelve a cerrar fuera del extremo roto.
    Stop en el 0,5 (punto medio del rango). Salida en rr·R (rr=0: mantener hasta las 15:55) o stop."""
    cfg = rs.ASSETS[asset]
    tick, cost = cfg["tick"], cfg["cost_pts"]
    bias = bias_series(sess)
    le = pd.Timestamp("2000-01-01 " + last_entry).time()
    out = []
    for d in sorted(sess):
        b = sess[d]
        if len(b) < n + 30:
            continue
        hi, lo = b["high"].iloc[:n].max(), b["low"].iloc[:n].min()
        R = hi - lo
        if R < 16 * tick:
            continue
        h, l, c = (b[x].to_numpy() for x in ("high", "low", "close"))
        tm = b.index.time
        k = side = None
        for i in range(n, len(b)):
            if tm[i] > le:
                break
            if c[i] > hi or c[i] < lo:
                k, side = i, (1 if c[i] > hi else -1)
                break
        if k is None or (use_bias and bias[d] != side):
            continue
        far, mid = (lo if side == 1 else hi), (hi + lo) / 2
        j = None
        for m in range(k + 1, len(b)):
            if tm[m] > le:
                break
            if (side == 1 and l[m] <= mid) or (side == -1 and h[m] >= mid):
                if not ((side == 1 and l[m] < far) or (side == -1 and h[m] > far)):
                    j = m
                break
            if (side == 1 and l[m] < far) or (side == -1 and h[m] > far):
                break
        if j is None:
            continue
        e = None
        for m in range(j + 1, len(b)):
            if tm[m] > le:
                break
            if (side == 1 and l[m] < far) or (side == -1 and h[m] > far):
                break
            if (side == 1 and c[m] > hi) or (side == -1 and c[m] < lo):
                e = m
                break
        if e is None:
            continue
        ep, stop = c[e], mid
        risk = side * (ep - stop)
        tgt = ep + side * rr * risk if rr else None
        xp, xi, why = rs._walk(b, e + 1, side, ep, stop, tgt, cost)
        out.append(rs._mk(d, b, side, e, ep, stop, xp, xi, why, cost))
    return out
