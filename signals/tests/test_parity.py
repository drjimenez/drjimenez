"""Comprueba que el motor en vivo genera las mismas operaciones que el backtest (research_v2.reentry)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))

import research as rs  # noqa: E402
import research_v2 as v2  # noqa: E402
from signals.app.engine import Engine, STRATEGY  # noqa: E402


def test_parity_mnq():
    sess = rs.load_sessions("MNQ")
    days = sorted(sess)
    ref = v2.reentry(sess, max_entries=STRATEGY["max_entries"])
    eng = Engine(risk_usd=200)
    for d in days:
        b = sess[d]
        for ts, row in zip(b.index, b.itertuples()):
            eng.on_bar("MNQ", ts.to_pydatetime(), row.open, row.high, row.low, row.close, emit=False)
    r = {(t.day, t.entry_time, t.side): t for t in ref}
    g = {(s.time[:10], s.time[11:19], 1 if s.side == "LONG" else -1): s for s in eng.signals}
    same = [k for k in set(r) & set(g) if abs(r[k].exit - (g[k].exit or 0)) < 0.01]
    print(f"backtest {len(r)} | motor {len(g)} | coinciden {len(same)}")
    print("solo backtest:", sorted(set(r) - set(g))[:5], "solo motor:", sorted(set(g) - set(r))[:5])
    assert len(same) == len(r) == len(g)


if __name__ == "__main__":
    test_parity_mnq()
