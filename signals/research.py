"""Investigación de ventaja estadística para señales intradía en futuros (proxies de histdata).

Estrategias:
  ORB  - Opening Range Breakout: rango de los primeros N minutos desde la apertura de sesión.
         Entrada al primer cierre de 1 min fuera del rango; stop en el lado opuesto (o en el medio);
         objetivo k·R o cierre de sesión.
  NBM  - Noise Boundary Momentum (Zarattini, Aziz y Barbon, 2024): bandas de "ruido" alrededor
         de la apertura calculadas con el movimiento medio desde la apertura a esa misma hora en
         los 14 días anteriores. Solo se evalúa cada 30 min. Entrada si el cierre rompe la banda;
         salida si vuelve a cruzarla (en un chequeo de 30 min), stop duro inicial o cierre.

Metodología anti-sobreajuste: los parámetros se eligen SOLO con 2022-2024 (in-sample) y se
informa el resultado de 2025-2026 (out-of-sample), que la optimización no ve.
Supuestos conservadores: si en una vela se tocan stop y objetivo, cuenta el stop.
"""
from __future__ import annotations

import itertools
import json
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import histdata_loader as hd  # noqa: E402

OUT = Path(__file__).resolve().parent / "results"

# Contratos micro. cost_pts = comisión ida y vuelta + 1 tick de slippage por lado, en puntos.
ASSETS = {
    "MNQ": dict(src="NSXUSD", point_value=2.0, tick=0.25, comm_rt=1.0, open="09:30", close="15:55"),
    "MES": dict(src="SPXUSD", point_value=5.0, tick=0.25, comm_rt=1.0, open="09:30", close="15:55"),
    "MGC": dict(src="XAUUSD", point_value=10.0, tick=0.10, comm_rt=1.0, open="08:20", close="13:25"),
}
for a in ASSETS.values():
    a["cost_pts"] = a["comm_rt"] / a["point_value"] + 2 * a["tick"]

SPLIT = pd.Timestamp("2025-01-01", tz="America/New_York")


def load_sessions(asset: str) -> dict[pd.Timestamp, pd.DataFrame]:
    cfg = ASSETS[asset]
    df = hd.load(cfg["src"], [2022, 2023, 2024, 2025], months_current=(2026, 11))
    s = df.between_time(cfg["open"], cfg["close"])
    days = {d: g for d, g in s.groupby(s.index.date) if len(g) > 0.8 * _session_len(cfg)}
    return {pd.Timestamp(d, tz="America/New_York"): g for d, g in days.items()}


def _session_len(cfg) -> int:
    o = pd.Timestamp("2000-01-01 " + cfg["open"])
    c = pd.Timestamp("2000-01-01 " + cfg["close"])
    return int((c - o).total_seconds() // 60) + 1


@dataclass
class Trade:
    day: str
    side: int
    entry_time: str
    entry: float
    stop: float
    exit: float
    exit_time: str
    reason: str
    risk_pts: float
    pnl_pts: float  # neto de costes
    r: float


def _walk(bars: pd.DataFrame, i0: int, side: int, entry: float, stop: float, target: float | None,
          cost: float, trail=None) -> tuple[float, int, str]:
    """Simula desde la vela i0 (siguiente a la entrada). trail(i, stop) puede devolver un precio de
    salida al cierre de la vela i (para NBM). Devuelve (precio_salida, índice, motivo)."""
    h, l, c = bars["high"].to_numpy(), bars["low"].to_numpy(), bars["close"].to_numpy()
    for i in range(i0, len(bars)):
        if (side == 1 and l[i] <= stop) or (side == -1 and h[i] >= stop):
            return stop, i, "SL"
        if target is not None and ((side == 1 and h[i] >= target) or (side == -1 and l[i] <= target)):
            return target, i, "TP"
        if trail is not None and trail(i):
            return c[i], i, "trail"
    return c[-1], len(bars) - 1, "EOD"


def _mk(day, bars, side, ei, entry, stop, xp, xi, why, cost) -> Trade:
    risk = abs(entry - stop)
    pnl = side * (xp - entry) - cost
    return Trade(str(day.date()), side, str(bars.index[ei].time()), round(entry, 3), round(stop, 3),
                 round(xp, 3), str(bars.index[xi].time()), why, round(risk, 3), round(pnl, 3),
                 round(pnl / (risk + cost), 4))


# ---------------------------------------------------------------- ORB
def orb(sessions, asset, n=15, rr=2.0, stop_mode="opposite", last_entry="11:30",
        trend_filter=False, min_risk_ticks=8):
    cfg = ASSETS[asset]
    cost = cfg["cost_pts"]
    trades = []
    days = sorted(sessions)
    closes = pd.Series({d: sessions[d]["close"].iloc[-1] for d in days})
    sma = closes.rolling(20).mean().shift(1)
    prev_close = closes.shift(1)
    le = pd.Timestamp("2000-01-01 " + last_entry).time()
    for d in days:
        b = sessions[d]
        if len(b) < n + 5:
            continue
        hi, lo = b["high"].iloc[:n].max(), b["low"].iloc[:n].min()
        c = b["close"].to_numpy()
        bias = 0
        if trend_filter and not np.isnan(sma[d]):
            bias = 1 if prev_close[d] > sma[d] else -1
        for i in range(n, len(b)):
            if b.index[i].time() > le:
                break
            side = 1 if c[i] > hi else -1 if c[i] < lo else 0
            if side == 0 or (bias and side != bias):
                continue
            entry = c[i]
            stop = (lo if side == 1 else hi) if stop_mode == "opposite" else (hi + lo) / 2
            if abs(entry - stop) < min_risk_ticks * cfg["tick"]:
                break
            tgt = entry + side * rr * abs(entry - stop) if rr else None
            xp, xi, why = _walk(b, i + 1, side, entry, stop, tgt, cost)
            trades.append(_mk(d, b, side, i, entry, stop, xp, xi, why, cost))
            break
    return trades


# ---------------------------------------------------------------- NBM
def nbm(sessions, asset, lookback=14, band_mult=1.0, check_every=30, first_check=30,
        hard_stop_mult=1.0, max_trades=2):
    cfg = ASSETS[asset]
    cost = cfg["cost_pts"]
    days = sorted(sessions)
    L = _session_len(cfg)
    # movimiento absoluto relativo desde la apertura, por minuto de sesión
    mv = np.full((len(days), L), np.nan)
    for k, d in enumerate(days):
        b = sessions[d]
        o = b["open"].iloc[0]
        idx = ((b.index - b.index[0]).total_seconds() // 60).astype(int)
        mv[k, idx[idx < L]] = np.abs(b["close"].to_numpy()[idx < L] / o - 1)
    trades = []
    for k, d in enumerate(days):
        if k < lookback + 1:
            continue
        sigma = np.nanmean(mv[k - lookback:k], axis=0) * band_mult
        b = sessions[d]
        o = b["open"].iloc[0]
        pc = sessions[days[k - 1]]["close"].iloc[-1]
        up_ref, dn_ref = max(o, pc), min(o, pc)
        mins = ((b.index - b.index[0]).total_seconds() // 60).astype(int).to_numpy()
        c = b["close"].to_numpy()
        checks = [i for i in range(len(b)) if mins[i] >= first_check - 1 and (mins[i] + 1) % check_every == 0]
        n_tr, i_from = 0, 0
        for i in checks:
            if i < i_from or n_tr >= max_trades or mins[i] >= L - 1 or np.isnan(sigma[mins[i]]):
                continue
            ub, lb = up_ref * (1 + sigma[mins[i]]), dn_ref * (1 - sigma[mins[i]])
            side = 1 if c[i] > ub else -1 if c[i] < lb else 0
            if side == 0:
                continue
            entry = c[i]
            band = ub if side == 1 else lb
            stop = entry - side * max(abs(entry - band), 0) * hard_stop_mult
            if abs(entry - stop) < 4 * cfg["tick"]:
                stop = entry - side * 4 * cfg["tick"]
            check_set = set(checks)

            def trail(j, side=side):
                if j not in check_set or np.isnan(sigma[mins[j]]):
                    return False
                lvl = up_ref * (1 + sigma[mins[j]]) if side == 1 else dn_ref * (1 - sigma[mins[j]])
                return (side == 1 and c[j] < lvl) or (side == -1 and c[j] > lvl)

            xp, xi, why = _walk(b, i + 1, side, entry, stop, None, cost, trail)
            trades.append(_mk(d, b, side, i, entry, stop, xp, xi, why, cost))
            n_tr += 1
            i_from = xi + 1
    return trades


# ---------------------------------------------------------------- métricas
def metrics(trades: list[Trade], pv: float) -> dict:
    if not trades:
        return dict(n=0)
    r = np.array([t.r for t in trades])
    usd = np.array([t.pnl_pts for t in trades]) * pv
    eq = np.cumsum(r)
    dd = (eq - np.maximum.accumulate(np.maximum(eq, 0))).min()
    gp, gl = r[r > 0].sum(), -r[r < 0].sum()
    days = pd.to_datetime([t.day for t in trades])
    yrs = max((days.max() - days.min()).days / 365.25, 0.25)
    return dict(n=len(r), win=round((r > 0).mean() * 100, 1), pf=round(gp / gl, 2) if gl else None,
                exp_r=round(r.mean(), 3), total_r=round(r.sum(), 1), maxdd_r=round(dd, 1),
                usd_per_micro=round(usd.sum(), 0), trades_per_year=round(len(r) / yrs, 0),
                t_stat=round(r.mean() / (r.std(ddof=1) / np.sqrt(len(r))), 2) if len(r) > 2 else None)


def split(trades):
    is_ = [t for t in trades if pd.Timestamp(t.day, tz="America/New_York") < SPLIT]
    oos = [t for t in trades if pd.Timestamp(t.day, tz="America/New_York") >= SPLIT]
    return is_, oos


GRIDS = {
    "ORB": dict(n=[5, 15, 30], rr=[1.0, 2.0, 3.0, 0], stop_mode=["opposite", "mid"],
                trend_filter=[False, True]),
    "NBM": dict(band_mult=[0.8, 1.0, 1.2], check_every=[30, 60], hard_stop_mult=[1.0, 2.0]),
}
FUNCS = {"ORB": orb, "NBM": nbm}


def run():
    OUT.mkdir(exist_ok=True)
    summary, all_rows = {}, []
    for asset, cfg in ASSETS.items():
        sess = load_sessions(asset)
        print(f"\n=== {asset}: {len(sess)} sesiones, coste {cfg['cost_pts']:.3f} pts")
        for strat, grid in GRIDS.items():
            best = None
            for combo in itertools.product(*grid.values()):
                p = dict(zip(grid.keys(), combo))
                tr = FUNCS[strat](sess, asset, **p)
                is_, oos = split(tr)
                mi, mo = metrics(is_, cfg["point_value"]), metrics(oos, cfg["point_value"])
                all_rows.append(dict(asset=asset, strat=strat, params=json.dumps(p),
                                     **{f"is_{k}": v for k, v in mi.items()},
                                     **{f"oos_{k}": v for k, v in mo.items()}))
                # selección solo in-sample: mayor t-stat con al menos 100 trades
                if mi.get("n", 0) >= 100 and (best is None or (mi["t_stat"] or -9) > best[1]["t_stat"]):
                    best = (p, mi, mo, tr)
            p, mi, mo, tr = best
            print(f"  {strat} mejor IS {p}\n     IS : {mi}\n     OOS: {mo}")
            summary[f"{asset}_{strat}"] = dict(params=p, in_sample=mi, out_of_sample=mo)
            pd.DataFrame([asdict(t) for t in tr]).to_csv(OUT / f"trades_{asset}_{strat}.csv", index=False)
    pd.DataFrame(all_rows).to_csv(OUT / "grid.csv", index=False)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    run()
