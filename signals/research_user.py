"""Método manual del usuario (cesta 2 MNQ + 3 MES), convertido a reglas para el backtest.

Operación 1 (a favor de la ruptura del rango de apertura del Nasdaq):
  - entrada al cierre de la vela de 1 min que cierra fuera del rango (hasta 11:30 ET);
  - stop inicial: pérdida de X USD de la cesta (el usuario no lo fija; se prueban varios);
  - cuando la ganancia máxima llega a +45 USD, stop en +20 USD; cuando llega a +100, stop en +60;
  - si no salta, cierre a las 15:55. Opcional: cerrar todo al llegar a la meta diaria.
Operación 2 (en contra de la ruptura, buscando el 0,5 de Fibonacci del rango):
  - solo si la operación 1 salió por el stop protegido (retroceso) antes de las 12:00;
  - entrada en ese momento, dirección contraria; stop inicial X USD;
  - a +25 USD de ganancia, stop a la entrada (empate);
  - objetivo: el Nasdaq toca el punto medio del rango; si no, cierre a las 15:55.
Cesta: valor = 2·2·NQ + 3·5·ES (USD). Máximos y mínimos de la cesta por vela = suma de máximos/mínimos
(exagera el recorrido: más stops, conservador). Stop antes que objetivo dentro de la misma vela.
Los cambios de stop se aplican desde la vela siguiente.
Costes: 1 USD de comisión ida y vuelta por micro + 1 tick por lado = 14,5 USD por operación de cesta.
"""
from __future__ import annotations

import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research as rs  # noqa: E402

W_NQ, W_ES = 2 * 2.0, 3 * 5.0
COST = 5 * 1.0 + 2 * (2 * 0.25 * 2.0) + 3 * (2 * 0.25 * 5.0)  # 14.5 USD


def baskets():
    nq, es = rs.load_sessions("MNQ"), rs.load_sessions("MES")
    out = {}
    for d in sorted(set(nq) & set(es)):
        j = nq[d].join(es[d], how="inner", lsuffix="_n", rsuffix="_e")
        if len(j) < 300:
            continue
        v = pd.DataFrame({k: W_NQ * j[f"{k}_n"] + W_ES * j[f"{k}_e"] for k in ("open", "high", "low", "close")})
        v["nq_c"], v["nq_h"], v["nq_l"] = j["close_n"], j["high_n"], j["low_n"]
        out[d] = v
    return out


def manage(v, i0, side, entry, init_loss, steps, target_fn=None, last_bar=None):
    """Recorre desde la vela i0. steps: lista (umbral_ganancia, nuevo_stop_en_ganancia).
    Devuelve (pnl_bruto_usd, índice_salida, motivo)."""
    h, l, c = v["high"].to_numpy(), v["low"].to_numpy(), v["close"].to_numpy()
    stop = -init_loss  # en USD de ganancia
    mfe = 0.0
    last = len(v) - 1 if last_bar is None else last_bar
    for i in range(i0, last + 1):
        adverse = side * ((l[i] if side == 1 else h[i]) - entry)
        favor = side * ((h[i] if side == 1 else l[i]) - entry)
        if adverse <= stop:
            return stop, i, "SL" if stop < 0 else "SL+"
        if target_fn is not None and target_fn(i):
            return side * (c[i] - entry), i, "TP"
        mfe = max(mfe, favor)
        for thr, new in steps:
            if mfe >= thr:
                stop = max(stop, new)
    return side * (c[last] - entry), last, "EOD"


def day_trades(v, n=15, init_loss=200, daily_goal=None, second=True, last_entry="11:30"):
    tm = v.index.time
    nq_c, nq_h, nq_l = v["nq_c"].to_numpy(), v["nq_h"].to_numpy(), v["nq_l"].to_numpy()
    hi, lo = nq_h[:n].max(), nq_l[:n].min()
    mid = (hi + lo) / 2
    le = pd.Timestamp("2000-01-01 " + last_entry).time()
    k = side = None
    for i in range(n, len(v)):
        if tm[i] > le:
            break
        if nq_c[i] > hi or nq_c[i] < lo:
            k, side = i, (1 if nq_c[i] > hi else -1)
            break
    if k is None:
        return []
    c = v["close"].to_numpy()
    res = []
    steps1 = [(45, 20), (100, 60)]
    if daily_goal:
        tgt1 = lambda i: side * (c[i] - c[k]) >= daily_goal + COST  # noqa: E731
    else:
        tgt1 = None
    p1, x1, why1 = manage(v, k + 1, side, c[k], init_loss, steps1, tgt1)
    res.append(dict(leg=1, pnl=p1 - COST, why=why1))
    if second and why1 == "SL+" and tm[x1] <= pd.Timestamp("2000-01-01 12:00").time() and x1 + 1 < len(v):
        s2, e2 = -side, c[x1]
        hit_mid = (lambda i: nq_l[i] <= mid) if s2 == -1 else (lambda i: nq_h[i] >= mid)
        p2, _, why2 = manage(v, x1 + 1, s2, e2, init_loss, [(25, 0)], hit_mid)
        res.append(dict(leg=2, pnl=p2 - COST, why=why2))
    return res


def run(bk, **kw):
    rows = []
    for d, v in bk.items():
        for t in day_trades(v, **kw):
            rows.append(dict(day=str(d.date()), **t))
    return pd.DataFrame(rows)


def summarize(df, ndays):
    out = {}
    for name, g in [("total", df), ("op1", df[df.leg == 1]), ("op2", df[df.leg == 2])]:
        if len(g) == 0:
            continue
        out[name] = dict(n=len(g), win=round((g.pnl > 0).mean() * 100, 1), media_usd=round(g.pnl.mean(), 1),
                         t=round(g.pnl.mean() / (g.pnl.std(ddof=1) / np.sqrt(len(g))), 2))
    daily = df.groupby("day").pnl.sum()
    out["usd_por_dia_operado"] = round(daily.mean(), 1)
    out["usd_por_dia_calendario"] = round(daily.sum() / ndays, 1)
    out["dias_ganadores"] = round((daily > 0).mean() * 100, 1)
    return out


if __name__ == "__main__":
    import funded_sim as f  # noqa: F401
    import prop_sim as ps

    pd.set_option("display.width", 240)
    bk = baskets()
    days = sorted(bk)
    split = rs.SPLIT
    rows, keep = [], {}
    for n, il, goal, sec in itertools.product([5, 15], [100, 200, 300, 600], [None, 400], [False, True]):
        df = run(bk, n=n, init_loss=il, daily_goal=goal, second=sec)
        isd = df[pd.to_datetime(df.day).dt.tz_localize("America/New_York") < split]
        osd = df[pd.to_datetime(df.day).dt.tz_localize("America/New_York") >= split]
        nis = sum(1 for d in days if d < split)
        a, b = summarize(isd, nis), summarize(osd, len(days) - nis)
        keep[(n, il, goal, sec)] = df
        rows.append(dict(rango=n, stop_ini=il, meta_dia=goal or "-", op2=sec,
                         media_op1_is=a["op1"]["media_usd"], media_op1_oos=b["op1"]["media_usd"],
                         media_op2_is=a.get("op2", {}).get("media_usd"), media_op2_oos=b.get("op2", {}).get("media_usd"),
                         usd_dia_is=a["usd_por_dia_calendario"], usd_dia_oos=b["usd_por_dia_calendario"],
                         t_is=a["total"]["t"], t_oos=b["total"]["t"], win_dias_oos=b["dias_ganadores"]))
    g = pd.DataFrame(rows)
    print(g.to_string(index=False))
    g.to_csv(HERE / "results" / "user_method_grid.csv", index=False)

    # Salidas de la operación 1 (variante más parecida a lo descrito: rango 15, stop 200, sin meta, con op2)
    df = keep[(15, 200, None, True)]
    print("\nSalidas op1:", df[df.leg == 1].why.value_counts(normalize=True).round(3).to_dict())
    print("Salidas op2:", df[df.leg == 2].why.value_counts(normalize=True).round(3).to_dict())
    print("Ganancia media cuando sale por stop protegido (SL+) op1:",
          round(df[(df.leg == 1) & (df.why == "SL+")].pnl.mean(), 1), "USD")

    # LucidFlex 25K (SUPUESTOS a confirmar): objetivo 1.250, pérdida máx. 1.000 EOD, consistencia 40 %, mín. 2 días
    rules = dict(profit_target=1250, max_drawdown=1000, drawdown_type="eod_trailing", trail_lock=100,
                 daily_loss_limit=0, consistency=0.4, min_days=2, max_days=60)
    rng = np.random.default_rng(1)
    sim = []
    for key in [(15, 200, None, True), (15, 200, 400, True), (5, 200, None, True), (15, 100, None, False)]:
        df = keep[key]
        p = pd.Series(0.0, index=[str(d.date()) for d in days])
        p.update(df.groupby("day").pnl.sum())
        d = p.to_numpy()
        s, s0 = ps.simulate(d, rules, 1, n_sims=8000), ps.simulate(rng.permutation(d - d.mean()), rules, 1, n_sims=8000)
        sim.append(dict(variante=f"rango {key[0]}m, stop ini ${key[1]}, meta {key[2] or '-'}, op2 {key[3]}",
                        aprueba=s["pass_prob"], dias=s["median_days"], en_15_dias=s["p_within_15_days"],
                        sin_ventaja=s0["pass_prob"]))
    print("\nLucidFlex 25K (supuestos: objetivo $1.250, DD $1.000 EOD, consistencia 40 %):")
    print(pd.DataFrame(sim).to_string(index=False))
