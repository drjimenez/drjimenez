"""Descarga y caché de velas de 1 minuto de histdata.com (formato ASCII M1).

Instrumentos usados como proxy de futuros CME:
    NSXUSD -> Nasdaq 100 (NQ / MNQ)
    SPXUSD -> S&P 500    (ES / MES)
    XAUUSD -> Oro        (GC / MGC)
    WTIUSD -> Petróleo   (CL / MCL)

Las horas de histdata están en EST fijo (UTC-5, sin horario de verano). Se convierten a
America/New_York para que las sesiones (apertura 9:30 ET) queden bien alineadas todo el año.
"""
from __future__ import annotations

import io
import re
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

BASE = "https://www.histdata.com"
DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "histdata"
UA = {"User-Agent": "Mozilla/5.0"}


def _download(pair: str, year: int, month: int | None) -> bytes:
    path = f"/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/{pair.lower()}/{year}"
    if month:
        path += f"/{month}"
    s = requests.Session()
    page = s.get(BASE + path, headers=UA, timeout=60).text
    tk = re.search(r'name="tk" id="tk" value="([0-9a-f]+)"', page)
    if not tk:
        raise RuntimeError(f"sin token para {pair} {year}/{month}")
    datemonth = f"{year}{month:02d}" if month else str(year)
    form = {"tk": tk.group(1), "date": str(year), "datemonth": datemonth,
            "platform": "ASCII", "timeframe": "M1", "fxpair": pair.upper()}
    r = s.post(BASE + "/get.php", data=form, headers={**UA, "Referer": BASE + path}, timeout=120)
    r.raise_for_status()
    if not r.content.startswith(b"PK"):
        raise RuntimeError(f"respuesta no es zip para {pair} {year}/{month}")
    return r.content


def _parse(zip_bytes: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        raw = z.read(name).decode()
    df = pd.read_csv(io.StringIO(raw), sep=";", header=None,
                     names=["ts", "open", "high", "low", "close", "vol"])
    t = pd.to_datetime(df["ts"], format="%Y%m%d %H%M%S")
    t = t.dt.tz_localize("Etc/GMT+5").dt.tz_convert("America/New_York")
    out = df[["open", "high", "low", "close"]].astype("float64")
    out.index = pd.DatetimeIndex(t, name="time")
    return out


def load(pair: str, years: list[int], months_current: tuple[int, int] | None = None) -> pd.DataFrame:
    """Devuelve velas de 1 minuto. Los años completos se bajan en un zip; el año en curso,
    mes a mes hasta `months_current=(año, último_mes)`."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    jobs = [(y, None) for y in years]
    if months_current:
        y, last = months_current
        jobs += [(y, m) for m in range(1, last + 1)]
    frames = []
    for y, m in jobs:
        f = DATA_DIR / f"{pair.upper()}_{y}{'' if m is None else f'_{m:02d}'}.pkl.gz"
        if not f.exists():
            for attempt in range(4):
                try:
                    _parse(_download(pair, y, m)).to_pickle(f)
                    break
                except Exception as e:  # noqa: BLE001
                    if attempt == 3:
                        print(f"  ! {pair} {y}/{m}: {e}")
                    time.sleep(2 * (attempt + 1))
            time.sleep(1)
        if f.exists():
            frames.append(pd.read_pickle(f))
    df = pd.concat(frames).sort_index()
    return df[~df.index.duplicated()]


if __name__ == "__main__":
    for p in ["NSXUSD", "SPXUSD", "XAUUSD", "WTIUSD"]:
        d = load(p, [2022, 2023, 2024, 2025], months_current=(2026, 11))
        print(p, len(d), d.index.min(), d.index.max())
