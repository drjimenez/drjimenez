# Sistema de señales para futuros (cuentas fondeadas)

Analiza el mercado minuto a minuto, muestra un **score de −100 (corto) a +100 (largo)** por activo y emite
**señales de entrada y salida** que tú ejecutas a mano en tu plataforma. No ejecuta órdenes; está pensado
para prop firms que no permiten bots.

> Proyecto de investigación. No es asesoramiento financiero. Los resultados son simulados con datos *proxy*
> y no garantizan resultados futuros.

## 1. Qué dice la investigación

Datos: velas de 1 minuto de histdata.com (índices cash y oro spot como proxy de MNQ, MES y MGC),
**enero 2022 → noviembre 2026** (~1.100 sesiones por activo). Costes de micro futuros: 1 USD de comisión ida
y vuelta y 1 tick de slippage por lado. Si en una vela se tocan el stop y el objetivo, cuenta el stop.

Método: los parámetros se eligen **solo con 2022-2024** y se validan en **2025-2026** (fuera de muestra).
Se probaron 72 combinaciones de dos familias con evidencia publicada:

- **ORB** (Opening Range Breakout): rango de los primeros N minutos y entrada en la ruptura.
- **NBM** (*Noise Boundary Momentum*, Zarattini et al. 2024): ruptura de una banda de "ruido" intradía.

Resultado (`python3 signals/research.py` → `signals/results/`):

| Activo | Estrategia | Fuera de muestra |
|---|---|---|
| **MNQ** | **ORB 5 min + filtro de tendencia diaria + mantener hasta el cierre** | **+0,27 R/op., PF 1,31** ✅ |
| MNQ | NBM | ≈ 0 |
| MES | ORB y NBM | negativo |
| MGC | ORB y NBM | negativo |

Solo **un grupo de reglas es robusto**: ORB en MNQ con filtro de tendencia y salida al cierre. Es positivo en ambos
períodos con rangos de 5, 15 y 30 minutos. En R es positivo **todos los años** (2022-2026: +0,64 / +0,25 / +0,21 /
+0,29 / +0,24 R por operación).

| Estrategia validada (MNQ, 2022-2026) | |
|---|---|
| Operaciones | 885 (~180 al año) |
| Acierto | **15 %** |
| Expectativa | +0,34 R por operación |
| Profit factor | 1,40 |
| t-stat | 2,2 |
| Peor racha acumulada | −52 R |

**Cómo gana:** muchas pérdidas pequeñas de −1 R y unos pocos días de tendencia muy grandes (+10 R a +30 R).
El 5 % de los mejores días aporta más que todo el beneficio neto. Si cierras antes o pones un objetivo fijo,
la ventaja desaparece. Se comprobó: con objetivos de 4 a 8 R la expectativa cae a ≈ 0.

### Reglas de la señal (MNQ)

1. Antes de la apertura: **sesgo** = largo si el cierre de ayer (15:55 ET) > SMA de 20 días; corto si está por debajo.
2. **Rango de apertura** = máximo y mínimo de 09:30 a 09:34 ET.
3. Entre 09:35 y 11:30 ET, primer cierre de 1 minuto **fuera del rango a favor del sesgo** → entrada.
4. **Stop** = punto medio del rango. Si queda a menos de 8 ticks, no se opera ese día.
5. **Sin objetivo:** se mantiene hasta las **15:55 ET** o hasta el stop.
   **Reentrada:** si salta el stop y antes de las 11:30 ET hay otro cierre fuera del rango a favor del sesgo,
   se vuelve a entrar con el mismo stop (máximo 2 entradas al día). Ver `research_v2.py`: los stops más amplios y
   las entradas en retroceso empeoran el resultado fuera de muestra; la reentrada sube el valor esperado en Lucid Pro
   de ≈ +$1.440 a ≈ +$1.760 por intento.
6. **Tamaño** = riesgo en USD / (distancia al stop + costes) / 2 USD por punto, en micros.

## 2. Evaluación de prop firm (Monte Carlo)

`python3 signals/prop_sim.py` remuestrea días reales y aplica las reglas de `signals/prop_rules.json`.
**Los valores de ese archivo son un EJEMPLO** (50K, objetivo 3.000, drawdown EOD trailing 2.000, límite diario 1.200,
consistencia 50 %). Sustitúyelos por las reglas vigentes de tu cuenta de Lucid.

Con riesgo fijo de 200 USD por operación:

| Escenario | Probabilidad de aprobar | Días (mediana) | Sin ventaja (azar) |
|---|---|---|---|
| Con regla de consistencia 50 % | ~13 % | 34 | ~5 % |
| **Sin regla de consistencia** | **~41 %** | **13** | ~25 % |

**La regla de consistencia es decisiva.** Esta estrategia concentra el beneficio en pocos días, así que choca con
cualquier regla del tipo "ningún día puede ser más del X % del total". Antes de pagar una evaluación, comprueba
si tu cuenta la tiene y en qué fase (evaluación o fondeada/retiros).

### Lucid 50K (reglas reales, diciembre 2026)

| Plan | Consistencia en evaluación | Aprueba (riesgo $200) | Por azar |
|---|---|---|---|
| Flex | 40 % / 50 % | 6 % / 13 % | 2 % / 5 % |
| **Pro** | **no tiene** | **41 % (mediana 13 días)** | 25 % |

Embudo Pro completo (`lucid_pro_funnel.py`) con las reglas de la fondeada Pro (retiro con ≥ $500 de beneficio en el
ciclo, 3 días entre retiros, consistencia 40 %) y $126 por intento. Con riesgo de $200:
aprueba 41 % (mediana 13 días), cobra alguna vez el 25 % de las fondeadas, retiro medio ≈ $3.700 por fondeada,
**valor esperado ≈ +$1.400 por intento** (sin ventaja: ≈ +$90). Con consistencia en la fondeada, retirar en cuanto se
permita es lo mejor; dejar más colchón no compensa. Supuesto no confirmado: reparto 90 %.

## 3. Arquitectura

```
TradingView (datos CME en tiempo real)
  └─ indicador pine/tv_bar_feed.pine ── alerta webhook cada vela de 1 min ──┐
                                                                         ▼
                                    Servidor (VPS) · FastAPI · app/server.py
                                    ├─ app/engine.py  motor: score, rango, señales, stop, salida
                                    ├─ state/state.json  historia y señales (sobrevive reinicios)
                                    ├─ notificaciones → ntfy (app iOS) y/o Telegram
                                    └─ /api/stream (SSE) ──► Dashboard PWA (iPhone / Mac)
```

- **Motor = backtest:** `tests/test_parity.py` reproduce las 885 operaciones del backtest una a una (885/885).
  También se comprobó el camino del webhook: misma entrada, stop y salida que el backtest.
- **Score (−100…+100):** tendencia diaria (30 %), momentum frente al ruido típico de esa hora (30 %), precio
  frente a su media de sesión (20 %) y posición frente al rango de apertura (20 %). Indica el **sesgo**, no una
  probabilidad. MES y MGC muestran el score pero **no emiten señales**, porque no superaron la validación.

## 4. Puesta en marcha

### a) Prueba local en modo demo (sin datos en vivo)

```bash
pip install -r signals/requirements-server.txt
python3 signals/histdata_loader.py          # descarga ~5 años de velas (la primera vez)
cd signals && DEMO=1 SIGNALS_TOKEN=demo uvicorn app.server:app --port 8000
# abre http://localhost:8000/?token=demo
```

El modo demo repite días reales de los últimos meses a velocidad acelerada.

### b) Producción en un VPS

1. Contrata un VPS pequeño (1 vCPU / 1 GB basta) y apunta un dominio o subdominio a su IP.
2. En el servidor: `git clone` del repositorio, `cp .env.example .env` y rellena `DOMAIN`, `SIGNALS_TOKEN`,
   `WEBHOOK_SECRET`, `RISK_USD` y las notificaciones.
3. `docker compose up -d --build`. Caddy obtiene el certificado HTTPS automáticamente.
4. **TradingView** (plan con webhooks y datos de CME en tiempo real):
   - Abre un gráfico de **1 minuto** de `MNQ1!` (y, si quieres el score, `MES1!` y `MGC1!` en otros gráficos).
   - Pega `pine/tv_bar_feed.pine` en el Pine Editor, añádelo al gráfico y pon tu `WEBHOOK_SECRET` en los ajustes.
   - Crea una alerta: Condición = *Feed de velas → servidor de señales* → *Cualquier llamada a la función alert()*;
     Notificaciones → Webhook URL = `https://TU-DOMINIO/api/bar`. Una alerta por símbolo.
5. **iPhone:** abre `https://TU-DOMINIO/?token=TU_TOKEN` en Safari → Compartir → **Añadir a pantalla de inicio**.
   **Mac:** el mismo enlace en Safari o Chrome (puedes instalarlo como app).
6. **Avisos con la app cerrada:** instala **ntfy** en el iPhone y suscríbete al tema de `NTFY_URL` (elige un nombre
   largo y difícil de adivinar), o configura un bot de Telegram. Con el dashboard abierto también suena y vibra.

Los primeros 20 días el filtro de tendencia usa la SMA20 diaria que envía TradingView. Después usa su propia
historia de cierres de las 15:55 ET, igual que el backtest.

## 5. Mantener la investigación al día

```bash
python3 signals/research.py      # rejilla IS/OOS en los 3 activos
python3 signals/prop_sim.py      # validación anual + Monte Carlo con prop_rules.json
python3 signals/tests/test_parity.py
```

## 6. Limitaciones

- **Proxies:** NSXUSD, SPXUSD y XAUUSD no son los futuros. Intradía se parecen mucho, pero hay diferencias de base y de
  horario. Antes de operar con dinero real, confirma con 2-4 semanas de señales en vivo o en una cuenta de práctica.
- **Significación moderada:** t-stat 2,2 en el total y 1,2 fuera de muestra. La ventaja es real pero pequeña y con
  rachas perdedoras largas. Una racha de 15-20 pérdidas seguidas es normal.
- **Ejecución manual:** entras unos segundos después del cierre de la vela. El backtest ya descuenta 1 tick por lado.
  Más deslizamiento reduce la ventaja.
- El contenedor Docker se construyó y probó (salud, token, webhook, persistencia tras reinicio). No se probó
  la obtención del certificado HTTPS ni el script de instalación en un VPS real.
