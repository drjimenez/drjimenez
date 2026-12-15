"""Comprueba que el motor en vivo genera las mismas operaciones que el backtest (research.orb)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))

import research as rs  # noqa: E402
from signals.app.engine import Engine  # noqa: E402


def test_parity_mnq(max_days=None):
    sess = rs.load_sessions("MNQ")
    days = sorted(sess)[:max_days] if max_days else sorted(sess)
    sess = {d: sess[d] for d in days}
    ref = {t.day: t for t in rs.orb(sess, "MNQ", n=5, rr=0, stop_mode="mid", trend_filter=True)}
    eng = Engine(risk_usd=200)
    for d in days:
        b = sess[d]
        for ts, row in zip(b.index, b.itertuples()):
            eng.on_bar("MNQ", ts.to_pydatetime(), row.open, row.high, row.low, row.close, emit=False)
    got = {s.time[:10]: s for s in eng.signals}
    common = set(ref) & set(got)
    same = [d for d in common if ref[d].side == (1 if got[d].side == "LONG" else -1)
            and abs(ref[d].entry - got[d].entry) < 0.01 and abs(ref[d].exit - (got[d].exit or 0)) < 0.01]
    print(f"backtest {len(ref)} | motor {len(got)} | coinciden {len(same)}")
    only_ref, only_got = sorted(set(ref) - set(got)), sorted(set(got) - set(ref))
    print("solo backtest:", only_ref[:10], "solo motor:", only_got[:10])
    assert len(same) / max(len(ref), 1) > 0.98


if __name__ == "__main__":
    test_parity_mnq()
