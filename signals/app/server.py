"""Servidor de señales: recibe velas (webhook de TradingView o repetición demo), ejecuta el motor,
publica el estado en tiempo real (SSE) al dashboard y envía notificaciones.

Variables de entorno:
  SIGNALS_TOKEN       clave para abrir el dashboard (obligatoria en producción)
  WEBHOOK_SECRET      secreto que TradingView incluye en cada vela (obligatorio en producción)
  RISK_USD            riesgo por operación en USD para calcular contratos (por defecto 200)
  TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID   notificaciones por Telegram (opcional)
  NTFY_URL            p. ej. https://ntfy.sh/mi-tema-secreto, notificaciones push con la app ntfy (opcional)
  STATE_DIR           carpeta para guardar historia y señales (por defecto ./state)
  DEMO                1 = repite días históricos en bucle (sin datos en vivo)
  DEMO_SPEED          velas por segundo en modo demo (por defecto 20)
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from .account import PRESETS, Account
from .engine import ASSETS, Engine, ET, map_symbol

HERE = Path(__file__).resolve().parent
STATE_DIR = Path(os.getenv("STATE_DIR", HERE.parent / "state"))
TOKEN = os.getenv("SIGNALS_TOKEN", "")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")
DEMO = os.getenv("DEMO", "0") == "1"
DEMO_SPEED = float(os.getenv("DEMO_SPEED", "20"))

clients: set[asyncio.Queue] = set()
notify_queue: asyncio.Queue = asyncio.Queue()


def broadcast(kind: str, data: dict):
    msg = {"event": kind, "data": json.dumps(data, default=str)}
    for q in list(clients):
        if q.qsize() < 500:
            q.put_nowait(msg)
    if kind in ("signal", "exit"):
        notify_queue.put_nowait((kind, data))
        save_state()


engine = Engine(risk_usd=float(os.getenv("RISK_USD", "200")), on_event=broadcast)


# ---------------------------------------------------------------- persistencia
def save_state():
    if DEMO:
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    from dataclasses import asdict
    data = dict(history=engine.export_history(), signals=[asdict(s) for s in engine.signals[-500:]])
    tmp = STATE_DIR / "state.json.tmp"
    tmp.write_text(json.dumps(data))
    tmp.replace(STATE_DIR / "state.json")


def load_state():
    f = STATE_DIR / "state.json"
    if DEMO or not f.exists():
        return
    from .engine import Signal
    data = json.loads(f.read_text())
    engine.import_history(data.get("history", {}))
    engine.signals = [Signal(**s) for s in data.get("signals", [])]


# ---------------------------------------------------------------- notificaciones
def _fmt(kind: str, d: dict) -> str:
    cfg = ASSETS[d["asset"]]
    if kind == "signal":
        arrow = "🟢 LARGO" if d["side"] == "LONG" else "🔴 CORTO"
        return (f"{arrow} {d['asset']} ({cfg['name']})\nEntrada ≈ {d['entry']:.2f}\nStop {d['stop']:.2f} "
                f"({d['risk_pts']} pts)\nContratos: {d['contracts']} micro (riesgo ≈ ${d['risk_usd']})\n"
                f"Salida: {d['exit_rule']}\nScore {d['score']:+.0f}")
    why = "STOP tocado" if d["status"] == "STOP" else "CERRAR posición (fin de ventana)"
    return f"⏹ {d['asset']}: {why}\nSalida ≈ {d['exit']:.2f} | {d['r']:+.2f} R | ${d['pnl_usd']:+.0f}"


async def notifier():
    async with httpx.AsyncClient(timeout=10) as http:
        while True:
            kind, d = await notify_queue.get()
            text = ("[DEMO] " if DEMO else "") + _fmt(kind, d)
            try:
                if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
                    await http.post(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                                    json={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text})
                if os.getenv("NTFY_URL"):
                    title = text.split("\n")[0].encode("ascii", "ignore").decode().strip()
                    await http.post(os.environ["NTFY_URL"], content=text.encode(),
                                    headers={"Title": title or "Senal", "Priority": "high"})
            except Exception as e:  # noqa: BLE001
                print("notificación fallida:", e)


# ---------------------------------------------------------------- modo demo
async def demo_loop():
    """Repite días reales (datos de histdata en caché) a velocidad acelerada."""
    import sys
    sys.path.insert(0, str(HERE.parent))
    import research as rs
    sess = {a: rs.load_sessions(a) for a in ASSETS}
    days = sorted(set.intersection(*[set(s) for s in sess.values()]))
    recent = days[-120:]
    while True:
        global engine
        day = random.choice(recent)
        eng = Engine(risk_usd=engine.risk_usd, on_event=broadcast)
        # calentamiento silencioso con los 30 días previos
        k = days.index(day)
        for d in days[max(0, k - 30):k]:
            for a in ASSETS:
                for ts, r in zip(sess[a][d].index, sess[a][d].itertuples()):
                    eng.on_bar(a, ts.to_pydatetime(), r.open, r.high, r.low, r.close, emit=False)
        engine = eng
        bars = sorted((ts, a, r) for a in ASSETS for ts, r in zip(sess[a][day].index, sess[a][day].itertuples()))
        for ts, a, r in bars:
            engine.on_bar(a, ts.to_pydatetime(), r.open, r.high, r.low, r.close)
            await asyncio.sleep(1 / DEMO_SPEED / len(ASSETS))
        await asyncio.sleep(10)


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_state()
    tasks = [asyncio.create_task(notifier())]
    if DEMO:
        tasks.append(asyncio.create_task(demo_loop()))
    yield
    for t in tasks:
        t.cancel()
    save_state()


app = FastAPI(title="Señales de futuros", lifespan=lifespan)


def _auth(request: Request):
    if not TOKEN:
        return
    tok = request.query_params.get("token") or request.headers.get("x-token", "")
    if not secrets.compare_digest(tok, TOKEN):
        raise HTTPException(401, "token inválido")


# ---------------------------------------------------------------- API
@app.get("/api/state")
def state(request: Request):
    _auth(request)
    return JSONResponse(dict(engine.snapshot(), demo=DEMO, server_time=datetime.now(ET).isoformat()))


@app.get("/api/stream")
async def stream(request: Request):
    _auth(request)
    q: asyncio.Queue = asyncio.Queue()
    clients.add(q)

    async def gen():
        try:
            yield {"event": "snapshot", "data": json.dumps(dict(engine.snapshot(), demo=DEMO), default=str)}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    yield await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": datetime.now(ET).isoformat()}
        finally:
            clients.discard(q)

    return EventSourceResponse(gen())


@app.post("/api/risk")
async def set_risk(request: Request):
    _auth(request)
    body = await request.json()
    r = float(body.get("risk_usd", 0))
    if not 10 <= r <= 5000:
        raise HTTPException(400, "riesgo fuera de rango (10-5000)")
    engine.risk_usd = r
    return {"risk_usd": r}


@app.post("/api/bar")
async def bar(request: Request):
    """Webhook de TradingView. Cuerpo JSON:
    {"secret": "...", "symbol": "MNQ1!", "t": <ms apertura vela>, "o":..,"h":..,"l":..,"c":..,
     "pc": <cierre diario previo>, "sma": <SMA20 diaria>, "adr": <rango diario medio>}"""
    try:
        body = json.loads(await request.body())
    except json.JSONDecodeError:
        raise HTTPException(400, "JSON inválido")
    if WEBHOOK_SECRET and not secrets.compare_digest(str(body.get("secret", "")), WEBHOOK_SECRET):
        raise HTTPException(401, "secreto inválido")
    if DEMO:
        raise HTTPException(409, "servidor en modo demo")
    asset = map_symbol(str(body.get("symbol", "")))
    if not asset:
        raise HTTPException(400, f"símbolo no soportado: {body.get('symbol')}")
    if body.get("sma") and body.get("pc"):
        engine.set_daily_context(asset, float(body["pc"]), float(body["sma"]), float(body.get("adr") or 0) or None)
    t = datetime.fromtimestamp(int(body["t"]) / 1000, tz=timezone.utc)
    st = engine.states[asset]
    if st.last_time and t.astimezone(ET).isoformat() <= st.last_time:
        return {"ok": True, "dup": True}  # vela repetida o desordenada
    engine.on_bar(asset, t, float(body["o"]), float(body["h"]), float(body["l"]), float(body["c"]))
    if t.astimezone(ET).minute == 0:
        save_state()
    return {"ok": True, "asset": asset}


# ---------------------------------------------------------------- cuenta Lucid
ACCOUNT_FILE = STATE_DIR / "account.json"


def load_account() -> Account:
    if ACCOUNT_FILE.exists():
        try:
            return Account(**json.loads(ACCOUNT_FILE.read_text()))
        except Exception:  # noqa: BLE001
            pass
    return Account.from_preset("flex25_eval")


account = load_account()


def save_account():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = ACCOUNT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(account.to_dict()))
    tmp.replace(ACCOUNT_FILE)


def account_payload():
    return dict(config=account.to_dict(), summary=account.summary(engine.risk_usd),
                presets={k: v["name"] for k, v in PRESETS.items()})


@app.get("/api/account")
def get_account(request: Request):
    _auth(request)
    return account_payload()


@app.post("/api/account/config")
async def set_account_config(request: Request):
    """{"preset": "flex25_eval"} cambia de plan (conserva los días salvo "reset": true);
    cualquier otro campo (consistency, start, target, max_loss, dll, min_days...) lo ajusta."""
    global account
    _auth(request)
    body = await request.json()
    if body.get("preset"):
        if body["preset"] not in PRESETS:
            raise HTTPException(400, "plan desconocido")
        days = [] if body.get("reset") else account.days
        account = Account.from_preset(body["preset"])
        account.days = days
    for k in ("start", "target", "max_loss", "dll", "consistency", "payout_min"):
        if k in body:
            setattr(account, k, float(body[k]))
    for k in ("min_days", "payout_days"):
        if k in body:
            setattr(account, k, int(body[k]))
    save_account()
    return account_payload()


@app.post("/api/account/day")
async def set_account_day(request: Request):
    _auth(request)
    body = await request.json()
    date = str(body.get("date", ""))
    if len(date) != 10:
        raise HTTPException(400, "fecha inválida (AAAA-MM-DD)")
    account.set_day(date, float(body.get("pnl", 0)), float(body.get("payout", 0) or 0))
    save_account()
    return account_payload()


@app.delete("/api/account/day")
def delete_account_day(request: Request, date: str):
    _auth(request)
    account.delete_day(date)
    save_account()
    return account_payload()


@app.get("/api/health")
def health():
    return {"ok": True, "demo": DEMO}


STATIC = HERE / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def sw():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")
