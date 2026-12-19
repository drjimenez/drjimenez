"""Motor en vivo: recibe velas de 1 minuto por activo y produce el score (-100..+100), el estado
de la sesión y las señales de la estrategia validada (ORB + filtro de tendencia diaria).

Reproduce exactamente la lógica de research.orb (se comprueba en tests/test_parity.py).
Las velas se identifican por su hora de APERTURA en America/New_York.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field, asdict
from datetime import datetime, time, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

# Parámetros elegidos solo con datos 2022-2024 y validados en 2025-2026 (ver signals/results).
ASSETS = {
    "MNQ": dict(name="Micro Nasdaq 100", point_value=2.0, tick=0.25, comm_rt=1.0,
                open="09:30", close="15:55", signals=True),
    "MES": dict(name="Micro S&P 500", point_value=5.0, tick=0.25, comm_rt=1.0,
                open="09:30", close="15:55", signals=False),
    "MGC": dict(name="Micro Oro", point_value=10.0, tick=0.10, comm_rt=1.0,
                open="08:20", close="13:25", signals=False),
}
# max_entries=2: si salta el stop, se permite UNA reentrada en la siguiente ruptura a favor del sesgo
# (validado en signals/research_v2.py: elegido con 2022-2024, positivo en 2025-2026).
STRATEGY = dict(or_minutes=5, stop_mode="mid", last_entry="11:30", trend_sma=20,
                min_risk_ticks=8, noise_lookback=14, max_entries=2)

TV_PREFIX = {"MNQ": "MNQ", "NQ": "MNQ", "MES": "MES", "ES": "MES", "MGC": "MGC", "GC": "MGC",
             "NSXUSD": "MNQ", "SPXUSD": "MES", "XAUUSD": "MGC",
             # CFD de otros proveedores (precios ligeramente distintos a los futuros)
             "NAS100": "MNQ", "US100": "MNQ", "USTEC": "MNQ", "NDX": "MNQ",
             "SPX500": "MES", "US500": "MES", "SPX": "MES", "GOLD": "MGC"}


def map_symbol(raw: str) -> str | None:
    s = raw.upper().split(":")[-1]
    for k in sorted(TV_PREFIX, key=len, reverse=True):
        if s.startswith(k):
            return TV_PREFIX[k]
    return None


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def label(score: float) -> str:
    if score >= 60:
        return "Largo fuerte"
    if score >= 25:
        return "Largo"
    if score > -25:
        return "Neutral"
    if score > -60:
        return "Corto"
    return "Corto fuerte"


@dataclass
class Signal:
    id: str
    asset: str
    side: str           # LONG / SHORT
    time: str           # ISO ET
    entry: float
    stop: float
    risk_pts: float
    contracts: int
    risk_usd: float
    exit_rule: str
    score: float
    status: str = "OPEN"   # OPEN / STOP / CLOSED
    exit: float | None = None
    exit_time: str | None = None
    pnl_usd: float | None = None
    r: float | None = None


@dataclass
class AssetState:
    asset: str
    cfg: dict
    day: str | None = None
    price: float | None = None
    last_time: str | None = None
    session_open: float | None = None
    prev_close: float | None = None
    or_high: float | None = None
    or_low: float | None = None
    phase: str = "Fuera de sesión"
    bias: int = 0
    score: float = 0.0
    components: dict = field(default_factory=dict)
    entries_today: int = 0
    done_today: bool = False
    position: Signal | None = None
    # historia
    daily_closes: deque = field(default_factory=lambda: deque(maxlen=60))
    daily_ranges: deque = field(default_factory=lambda: deque(maxlen=60))
    moves: deque = field(default_factory=lambda: deque(maxlen=STRATEGY["noise_lookback"]))
    _today_moves: dict = field(default_factory=dict)
    _sess_hi: float = -math.inf
    _sess_lo: float = math.inf
    _sess_last: float | None = None
    _twap_sum: float = 0.0
    _twap_n: int = 0
    _or_hi: float = -math.inf
    _or_lo: float = math.inf
    ext_trend: dict | None = None  # contexto diario enviado por TradingView (opcional)

    def public(self) -> dict:
        d = {k: v for k, v in asdict(self).items() if not k.startswith("_") and k not in
             ("daily_closes", "daily_ranges", "moves", "cfg", "position", "ext_trend")}
        d["name"] = self.cfg["name"]
        d["signals_enabled"] = self.cfg["signals"]
        d["label"] = label(self.score)
        d["position"] = asdict(self.position) if self.position else None
        d["history_days"] = len(self.daily_closes)
        return d


class Engine:
    def __init__(self, risk_usd: float = 200.0, on_event: Callable[[str, dict], None] | None = None):
        self.risk_usd = risk_usd
        self.on_event = on_event or (lambda kind, data: None)
        self.states = {a: AssetState(a, c) for a, c in ASSETS.items()}
        self.signals: list[Signal] = []

    # ------------------------------------------------------------ utilidades
    def _cost(self, cfg) -> float:
        return cfg["comm_rt"] / cfg["point_value"] + 2 * cfg["tick"]

    def _finish_day(self, st: AssetState):
        if st._sess_last is not None:
            st.daily_closes.append(st._sess_last)
            st.daily_ranges.append(st._sess_hi - st._sess_lo)
            if st._today_moves:
                st.moves.append(dict(st._today_moves))
        st._sess_last = None

    def _new_day(self, st: AssetState, day: str):
        self._finish_day(st)
        st.day = day
        st.prev_close = st.daily_closes[-1] if st.daily_closes else None
        st.session_open = None
        st.or_high = st.or_low = None
        st._or_hi, st._or_lo = -math.inf, math.inf
        st._sess_hi, st._sess_lo = -math.inf, math.inf
        st._twap_sum, st._twap_n = 0.0, 0
        st._today_moves = {}
        st.entries_today = 0
        st.done_today = False
        st.bias = self._bias(st)

    def _bias(self, st: AssetState) -> int:
        # Prioridad: historia propia (idéntica al backtest); si aún no hay 20 días, el contexto
        # diario que envía TradingView.
        n = STRATEGY["trend_sma"]
        if len(st.daily_closes) >= n:
            closes = list(st.daily_closes)[-n:]
            pc, sma = closes[-1], sum(closes) / n
        elif st.ext_trend and st.ext_trend.get("sma") and st.ext_trend.get("prev_close"):
            pc, sma = st.ext_trend["prev_close"], st.ext_trend["sma"]
        else:
            return 0
        return 1 if pc > sma else -1

    def set_daily_context(self, asset: str, prev_close: float, sma: float, adr: float | None = None):
        st = self.states[asset]
        st.ext_trend = dict(prev_close=prev_close, sma=sma, adr=adr)
        st.bias = self._bias(st)

    # ------------------------------------------------------------ score
    def _score(self, st: AssetState, minute: int | None):
        comp = {}
        # 1) tendencia diaria: (cierre previo - SMA20) / rango diario medio
        pc = sma = adr = None
        if len(st.daily_closes) >= STRATEGY["trend_sma"]:
            closes = list(st.daily_closes)[-STRATEGY["trend_sma"]:]
            pc, sma = closes[-1], sum(closes) / len(closes)
        elif st.ext_trend and st.ext_trend.get("sma"):
            pc, sma, adr = st.ext_trend["prev_close"], st.ext_trend["sma"], st.ext_trend.get("adr")
        if not adr and len(st.daily_ranges) >= 5:
            adr = sum(list(st.daily_ranges)[-20:]) / len(list(st.daily_ranges)[-20:])
        if pc and sma and adr:
            comp["tendencia_diaria"] = max(-1, min(1, (pc - sma) / adr))
        if st.price is not None and st.session_open and minute is not None:
            o = st.session_open
            hist = [m.get(minute) for m in st.moves if m.get(minute) is not None]
            sigma = sum(hist) / len(hist) if len(hist) >= 5 else None
            if sigma is None and adr:
                sigma = 0.5 * adr / o * math.sqrt(max(minute, 1) / 390)
            if sigma:
                # 2) movimiento desde la apertura frente al ruido típico de esa hora
                comp["momentum_vs_ruido"] = max(-1, min(1, (st.price / o - 1) / sigma / 1.5))
                # 3) precio frente al precio medio de la sesión (TWAP)
                if st._twap_n:
                    tw = st._twap_sum / st._twap_n
                    comp["vs_precio_medio"] = max(-1, min(1, (st.price / tw - 1) / sigma))
            # 4) posición frente al rango de apertura
            if st.or_high is not None:
                hi, lo = st.or_high, st.or_low
                if st.price > hi:
                    comp["rango_apertura"] = 1.0
                elif st.price < lo:
                    comp["rango_apertura"] = -1.0
                elif hi > lo:
                    comp["rango_apertura"] = (st.price - (hi + lo) / 2) / ((hi - lo) / 2)
        w = dict(tendencia_diaria=30, momentum_vs_ruido=30, vs_precio_medio=20, rango_apertura=20)
        tot = sum(w[k] for k in comp)
        st.score = round(sum(comp[k] * w[k] for k in comp) / tot * 100, 1) if tot else 0.0
        st.components = {k: round(v * 100) for k, v in comp.items()}

    # ------------------------------------------------------------ ingestión
    def on_bar(self, asset: str, t: datetime, o: float, h: float, l: float, c: float, emit=True):
        st = self.states[asset]
        cfg = st.cfg
        t = t.astimezone(ET)
        so, sc = _t(cfg["open"]), _t(cfg["close"])
        day = t.date().isoformat()
        if st.day != day:
            self._new_day(st, day)
        st.price, st.last_time = c, t.isoformat()
        in_sess = so <= t.time() <= sc
        minute = None
        if in_sess:
            open_dt = t.replace(hour=so.hour, minute=so.minute, second=0, microsecond=0)
            minute = int((t - open_dt).total_seconds() // 60)
            if st.session_open is None:
                st.session_open = o
            st._sess_hi, st._sess_lo, st._sess_last = max(st._sess_hi, h), min(st._sess_lo, l), c
            st._twap_sum += (h + l + c) / 3
            st._twap_n += 1
            st._today_moves[minute] = abs(c / st.session_open - 1)
            n = STRATEGY["or_minutes"]
            if minute < n:
                st._or_hi, st._or_lo = max(st._or_hi, h), min(st._or_lo, l)
                st.phase = "Formando rango de apertura"
                if minute == n - 1:
                    st.or_high, st.or_low = st._or_hi, st._or_lo
            stopped_now = self._manage(st, t, h, l, c, sc, emit)
            if minute >= n and st.or_high is not None and not stopped_now:
                self._maybe_signal(st, t, c, emit)
        else:
            st.phase = "Fuera de sesión" if t.time() > sc or t.time() < so else st.phase
        self._score(st, minute)
        if emit:
            self.on_event("state", st.public())

    def _manage(self, st: AssetState, t, h, l, c, sc, emit):
        p = st.position
        if not p or p.status != "OPEN":
            return False
        side = 1 if p.side == "LONG" else -1
        exit_px = why = None
        if (side == 1 and l <= p.stop) or (side == -1 and h >= p.stop):
            exit_px, why = p.stop, "STOP"
        elif t.time() >= sc:
            exit_px, why = c, "CLOSED"
        if exit_px is None:
            return False
        cfg = st.cfg
        cost = self._cost(cfg)
        pnl_pts = side * (exit_px - p.entry) - cost
        p.status, p.exit, p.exit_time = why, exit_px, t.isoformat()
        p.pnl_usd = round(pnl_pts * cfg["point_value"] * p.contracts, 2)
        p.r = round(pnl_pts / (p.risk_pts + cost), 2)
        if why == "STOP" and st.entries_today < STRATEGY["max_entries"]:
            st.phase = f"Stop tocado · buscando reentrada ({st.entries_today + 1}/{STRATEGY['max_entries']})"
        else:
            st.done_today = True
            st.phase = "Operación cerrada (stop)" if why == "STOP" else "Operación cerrada al cierre"
        if emit:
            self.on_event("exit", asdict(p))
        return why == "STOP"

    def _maybe_signal(self, st: AssetState, t, c, emit):
        if not st.cfg["signals"]:
            st.phase = "Solo score (sin estrategia validada)"
            return
        if st.done_today or (st.position and st.position.status == "OPEN"):
            return
        if t.time() > _t(STRATEGY["last_entry"]):
            if st.entries_today == 0:
                st.phase = "Sin señal hoy"
            else:
                st.phase = "Operación cerrada (stop) · sin reentrada"
                st.done_today = True
            return
        if st.bias == 0:
            st.phase = "Sin filtro diario todavía: no se opera"
            return
        if st.entries_today == 0:
            st.phase = "Buscando ruptura " + {1: "alcista", -1: "bajista"}[st.bias]
        cfg = st.cfg
        if (st.or_high - st.or_low) / 2 < STRATEGY["min_risk_ticks"] * cfg["tick"]:
            st.phase = "Rango de apertura demasiado estrecho: hoy no se opera"
            st.done_today = True
            return
        side = 1 if c > st.or_high else -1 if c < st.or_low else 0
        if side == 0 or side != st.bias:
            return
        stop = (st.or_high + st.or_low) / 2
        risk = abs(c - stop)
        st.entries_today += 1
        cost = self._cost(cfg)
        contracts = int(self.risk_usd // ((risk + cost) * cfg["point_value"]))
        sig = Signal(id=f"{st.asset}-{st.day}-{st.entries_today}", asset=st.asset, side="LONG" if side == 1 else "SHORT",
                     time=t.isoformat(), entry=c, stop=stop, risk_pts=round(risk, 2),
                     contracts=contracts,
                     risk_usd=round(contracts * (risk + cost) * cfg["point_value"], 2),
                     exit_rule=f"Mantener hasta {cfg['close']} ET o stop", score=st.score)
        st.position = sig
        self.signals.append(sig)
        st.phase = "Señal activa" if st.entries_today == 1 else "Reentrada activa"
        if emit:
            self.on_event("signal", asdict(sig))

    def snapshot(self) -> dict:
        return dict(risk_usd=self.risk_usd, assets=[s.public() for s in self.states.values()],
                    signals=[asdict(s) for s in self.signals[-50:]][::-1])

    # ------------------------------------------------------------ persistencia mínima
    def export_history(self) -> dict:
        return {a: dict(closes=list(s.daily_closes), ranges=list(s.daily_ranges),
                        moves=[{str(k): v for k, v in m.items()} for m in s.moves])
                for a, s in self.states.items()}

    def import_history(self, data: dict):
        for a, h in data.items():
            if a in self.states:
                s = self.states[a]
                s.daily_closes.extend(h.get("closes", []))
                s.daily_ranges.extend(h.get("ranges", []))
                for m in h.get("moves", []):
                    s.moves.append({int(k): v for k, v in m.items()})
                s.bias = self._bias(s)
