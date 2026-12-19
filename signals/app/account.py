"""Seguimiento de una cuenta de prop firm (Lucid): el usuario registra su P&L diario y aquí se calculan
saldo, suelo del drawdown EOD trailing, colchón, objetivo, regla de consistencia y avisos.

Drawdown EOD trailing de Lucid: suelo = mayor saldo de cierre - pérdida máxima, y se bloquea en
saldo inicial + 100 cuando el mayor cierre llega a saldo inicial + pérdida máxima + 100.
Consistencia: el mejor día no puede superar el X % del beneficio total.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

PRESETS = {
    "flex25_eval": dict(name="LucidFlex 25K · Evaluación", start=25000, target=1250, max_loss=1000, dll=600,
                        consistency=0.40, min_days=2, phase="eval"),
    "flex25_funded": dict(name="LucidFlex 25K · Fondeada", start=25000, target=0, max_loss=1000, dll=600,
                          consistency=0.0, min_days=0, phase="funded", payout_days=5),
    "pro50_eval": dict(name="LucidPro 50K · Evaluación", start=50000, target=3000, max_loss=2000, dll=1200,
                       consistency=0.0, min_days=1, phase="eval"),
    "pro50_funded": dict(name="LucidPro 50K · Fondeada", start=50000, target=0, max_loss=2000, dll=1200,
                         consistency=0.40, min_days=0, phase="funded", payout_days=3, payout_min=500),
    "flex50_eval": dict(name="LucidFlex 50K · Evaluación", start=50000, target=3000, max_loss=2000, dll=1200,
                        consistency=0.40, min_days=2, phase="eval"),
}


@dataclass
class Account:
    preset: str = "flex25_eval"
    start: float = 25000
    target: float = 1250
    max_loss: float = 1000
    dll: float = 600
    consistency: float = 0.40
    min_days: int = 2
    phase: str = "eval"
    payout_days: int = 0
    payout_min: float = 0
    days: list = field(default_factory=list)  # [{"date": "YYYY-MM-DD", "pnl": float, "payout": float}]

    @classmethod
    def from_preset(cls, key: str) -> "Account":
        p = {k: v for k, v in PRESETS[key].items() if k != "name"}
        return cls(preset=key, **p)

    def set_day(self, date: str, pnl: float, payout: float = 0.0):
        self.days = [d for d in self.days if d["date"] != date]
        self.days.append(dict(date=date, pnl=round(float(pnl), 2), payout=round(float(payout), 2)))
        self.days.sort(key=lambda d: d["date"])

    def delete_day(self, date: str):
        self.days = [d for d in self.days if d["date"] != date]

    def to_dict(self) -> dict:
        return asdict(self)

    # ------------------------------------------------------------------ cálculos
    def summary(self, risk_usd: float = 0.0) -> dict:
        bal, peak = self.start, self.start
        lock_level = self.start + self.max_loss + 100
        locked = False
        best_day, traded, cycle_profit, days_since_payout = 0.0, 0, 0.0, 0
        for d in self.days:
            bal += d["pnl"]
            if d["pnl"] != 0:
                traded += 1
                days_since_payout += 1
            best_day = max(best_day, d["pnl"])
            cycle_profit += d["pnl"]
            if d.get("payout"):
                bal -= d["payout"]
                cycle_profit, days_since_payout = 0.0, 0
            peak = max(peak, bal)
            locked = locked or peak >= lock_level
        floor = self.start + 100 if locked else peak - self.max_loss
        cushion = bal - floor
        profit = bal - self.start
        out = dict(name=PRESETS.get(self.preset, {}).get("name", "Cuenta"), phase=self.phase, balance=round(bal, 2),
                   profit=round(profit, 2), floor=round(floor, 2), floor_locked=locked, lock_at=lock_level,
                   cushion=round(cushion, 2), peak=round(peak, 2), days_traded=traded, best_day=round(best_day, 2),
                   dll=self.dll, warnings=[], blown=cushion <= 0)
        if self.phase == "eval":
            need_total = self.target
            cons_ok = True
            if self.consistency and best_day > 0:
                need_total = max(self.target, best_day / self.consistency)
                cons_ok = profit > 0 and best_day <= self.consistency * profit
            out.update(target=self.target, remaining=round(max(0.0, self.target - profit), 2),
                       consistency=self.consistency, consistency_ok=cons_ok,
                       consistency_max_day=round(self.consistency * max(profit, 0), 2) if self.consistency else None,
                       need_total_for_consistency=round(need_total, 2),
                       remaining_with_consistency=round(max(0.0, need_total - profit), 2),
                       min_days=self.min_days, days_ok=traded >= self.min_days)
            out["passed"] = profit >= self.target and cons_ok and traded >= self.min_days and not out["blown"]
            if self.consistency and best_day > self.consistency * self.target:
                out["warnings"].append(
                    f"Tu mejor día (${best_day:,.0f}) supera el {self.consistency:.0%} del objetivo: necesitas "
                    f"${need_total:,.0f} de beneficio total para cumplir la consistencia.")
        else:
            elig = days_since_payout >= self.payout_days and cycle_profit >= max(self.payout_min, 0.01) and locked
            out.update(cycle_profit=round(cycle_profit, 2), days_since_payout=days_since_payout,
                       payout_days=self.payout_days, payout_min=self.payout_min, payout_eligible=elig,
                       withdrawable=round(max(0.0, bal - lock_level), 2) if locked else 0.0)
            if not locked:
                out["warnings"].append(f"El suelo aún no está bloqueado: se fija en ${self.start + 100:,.0f} "
                                       f"cuando tu saldo de cierre llegue a ${lock_level:,.0f}.")
        if risk_usd:
            if 2 * risk_usd >= cushion:
                out["warnings"].append(f"Dos stops seguidos (${2 * risk_usd:,.0f}) te dejarían sin colchón "
                                       f"(${cushion:,.0f} hasta el suelo). Baja el riesgo por operación.")
            if self.dll and 2 * risk_usd >= self.dll:
                out["warnings"].append(f"Dos stops seguidos (${2 * risk_usd:,.0f}) alcanzan el límite diario "
                                       f"(${self.dll:,.0f}).")
        if out["blown"]:
            out["warnings"].insert(0, "El saldo ha tocado el suelo del drawdown: la cuenta estaría perdida.")
        return out
