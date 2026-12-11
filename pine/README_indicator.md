# TTFM — Indicador Fractal Model (estilo TTrades)

Archivo: `pine/ttfm_indicator.pine` (Pine Script v6). Implementa las reglas de `docs/SPEC.md`.

## Cómo añadirlo en TradingView
1. Abre un gráfico (p. ej. BTCUSDT en 15m) y el **Pine Editor** (panel inferior).
2. Crea un script nuevo, borra el contenido y pega todo `ttfm_indicator.pine`.
3. Pulsa **Guardar** y después **Añadir al gráfico**.
4. En la configuración (⚙) elige la temporalidad HTF (por defecto `240` = 4H; `Auto` mapea
   1m→15m, 5m→1H, 15m/30m→4H, 1H→D, 4H→W) y ajusta reglas/colores.
5. Alertas: menú **Alertas → Crear alerta → Condición: TTFM** y elige
   `TTFM Sweep alcista`, `TTFM Sweep bajista`, `TTFM CISD long` o `TTFM CISD short`.

La HTF debe ser mayor que la temporalidad del gráfico (si no, la tabla muestra ⚠).

## Qué muestra
| Elemento | Significado |
|---|---|
| Velas a la derecha del precio | Últimas N velas HTF (cuerpo = caja, mechas = líneas). La de la derecha (más transparente) es la vela en formación **C3**; a su izquierda **C2** y **C1**. Debajo, la hora de apertura (o fecha si HTF ≥ 1D). |
| Líneas azules continuas | High/low de **C1** (rango que debe ser barrido), proyectadas durante C3. |
| Líneas naranjas discontinuas | High/low de **C2** (vela del barrido): el extremo barrido es la base del SL y el opuesto el TP. |
| Etiqueta `Sweep ▲ / ▼` | Al abrir C3: C2 barrió el low (high) de C1 y cerró dentro → sesgo alcista (bajista). |
| Fondo verde/rojo suave | Sesgo activo durante C3 mientras se busca entrada o hay señal. |
| Línea punteada `CISD pendiente` | Nivel CISD vigente = apertura de la 1ª vela de la serie opuesta más reciente. |
| Línea magenta + `CISD ▲ / ▼` | Confirmación: una vela LTF cerró a través del nivel → entrada al cierre. |
| Líneas Entrada / SL / TP | Entrada = cierre de la vela CISD; SL = extremo de C2 ± `slBufATR`×ATR14; TP = extremo opuesto de C2 (con R:R). |
| `✕ Invalidado` | El precio rompió el extremo de C2 antes del CISD: setup cancelado. |
| Tabla | HTF, sesgo, estado (Esperando / Sweep / CISD / Invalidado / Expirado / Objetivo alcanzado), R:R (estimado o de la señal) y velas transcurridas de C3 frente a `maxEntryBars`. |

## Reglas clave implementadas
- Velas HTF construidas manualmente con `timeframe.change()` (sin `request.security`, sin repintado);
  la primera vela HTF parcial del histórico se descarta.
- Si C2 barre **ambos** extremos de C1 → sin sesgo (caso ambiguo).
- Cada serie de velas solo puede confirmar un CISD una vez (el nivel se consume al cerrarse a través de él).
- Orden por vela LTF: invalidación → expiración (`maxEntryBars`) → objetivo alcanzado (opcional) → CISD.
- Si R:R < `minRR` la señal se omite y el setup sigue buscando otro CISD. Una sola señal por setup HTF.
- Por defecto el CISD solo se confirma con la vela LTF cerrada.

## Versión visual sin alertas (`ttfm_indicator_visual.pine`)

Variante del mismo indicador analizado en el backtest, con idéntica lógica de detección
(velas HTF C1/C2/C3, sweep, sesgo, CISD, invalidación y expiración), pero:

- **Sin `alertcondition`**: no crea alertas de sweep ni de entrada/salida.
- **Sin proyección de Entrada / SL / TP** ni fila de R:R en la tabla.

Úsala como herramienta de lectura del modelo fractal. Se añade igual: Pine Editor →
pegar el código → *Add to chart* (recomendado: gráfico 15m con HTF 240, o 1H con HTF D).

### Velas HTF al estilo TTrades (versión visual)

Replica el aspecto de los gráficos de ttrades.com:

- Velas HTF grandes y juntas a la derecha del precio: cuerpo verde suave (alcista) o gris
  oscuro (bajista), con borde y mechas negras. En tema oscuro conviene cambiar el color de
  "Borde y mechas" a un gris claro.
- Hora de apertura bajo cada vela en formato "2:00 AM" (hora de Nueva York).
- Línea negra del sweep: el extremo barrido de C1, extendido hasta la última vela.
- Línea amarilla **PSP** entre los extremos de C1 y C2 cuando hay divergencia SMT con el
  activo correlacionado (input "Activo correlacionado": p. ej. NQ ↔ ES, EURUSD ↔ GBPUSD).
- Numeración C1, C2, C3, C4... a partir de la vela barrida.
- En el gráfico: separador vertical azul en cada apertura HTF, caja sombreada con borde
  discontinuo del rango apertura→mecha de la vela HTF en curso con su etiqueta (p. ej. "C4"),
  línea gris de la apertura HTF y CISD como línea azul con un punto bajo la vela.
- Alineación "Nueva York (TTrades)": el día abre a las 18:00 NY (4H: 18, 22, 02, 06, 10, 14),
  configurable a 17:00 (forex) o 00:00. Se respeta el horario de verano.
- Modo Auto con los pares de TTrades: 1m→15m, 3m→30m, 5m→1H, 15m→4H, 1H→D, 4H→W, D→M.

Nota: el backtest en Python usó velas 4H alineadas a 00:00 UTC; con la alineación de Nueva York
los cortes de vela (y por tanto algunos setups) pueden diferir de los del backtest. Para
reproducir exactamente el backtest, elige "Sesión del símbolo (TradingView)" en un símbolo cripto.

### Fair Value Gaps y Order Blocks (versión visual)

Grupo de ajustes **"FVG / Order Blocks"**:

- **FVG del gráfico**: hueco de 3 velas (alcista si el low de la vela 3 queda por encima del
  high de la vela 1; bajista al revés). Filtro opcional de tamaño mínimo en × ATR14.
- **FVG de la temporalidad HTF**: la misma regla aplicada a las velas HTF del modelo; se dibujan
  con borde discontinuo y la etiqueta de la temporalidad (p. ej. "4H FVG").
- **Order Blocks**: cuando una vela cierra más allá del último swing (ruptura de estructura), el
  OB es la última vela contraria en el origen del impulso ("OB+" alcista, "OB-" bajista).
- Cada zona se extiende a la derecha hasta mitigarse (FVG rellenado por completo; OB con cierre
  al otro lado) y se oculta o queda en gris, según el ajuste. Línea discontinua del 50 %
  (consequent encroachment del FVG / mean threshold del OB).

## Protected swings (protected highs / lows)

Basado en el vídeo de TTrades sobre *protected swings*. Grupo de ajustes **"Protected swings"**.

**Regla (protected low; el high es simétrico):**
1. **Punto de interés.** Cualquiera de estos tres:
   - se barre el último mínimo de corto plazo (swing de 3 velas por defecto);
   - el precio entra en un FVG alcista;
   - SMT: el activo correlacionado barre su mínimo y este gráfico no.
2. **Seguimiento.** Se sigue el mínimo que se forma y la **serie de velas bajistas** que lo hizo.
3. **Confirmación.** Una vela cierra por encima de la apertura de esa serie. El mínimo queda **protegido** y es la invalidación de la tendencia.
4. **Violación.** Si la mecha lo supera, pasa a ser un *failure swing*: queda en gris con ✕, u oculto si así se configura.

**En el gráfico:**
- Línea gruesa "PL" (verde azulado) o "PH" (magenta), extendida hasta que se viola.
- Línea discontinua con el nivel de cierre que la confirmó.
- Fila **"Protegidos"** en el Dashboard con el último PL y PH vigentes.

**Opciones:**
- Longitud del swing de corto plazo.
- Usar o no los FVG y el SMT como punto de interés.
- Mostrar solo los swings a favor del sesgo HTF (C3).
- Ventana máxima para confirmar.
- Nº de swings visibles.
- Ocultar los violados.

**Backtest** (`backtest/protected_swing_test.py`, resultados en `results/protected_swings_comparison.csv`):
- Entrar en cada nuevo protected swing a favor del sesgo C2→C3, con SL en el swing y TP a 2R, **no mejora** el modelo.
- Multiplica el nº de operaciones (325 → ~2.100 en 4H→15m) con stops igual de ajustados (~0,35 %), así que los costes pesan todavía más.
- Sin costes queda en torno a 0R por operación.
- El concepto aporta lectura de la invalidación; no aporta ventaja estadística como señal mecánica.

## Ajustes al estilo del TTFM Pro+ (captura de TTrades en CL1!, modelo 1D–1M)

- **Dashboard estilo TTrades.** Texto sin fondo abajo a la derecha, con el color del tema:
  - símbolo y temporalidad, p. ej. `CL1! (1D)`;
  - modelo, p. ej. `1D–1M Model`;
  - cuenta regresiva con días, p. ej. `20D 07:28:28`;
  - sesgo, estado y SMT, p. ej. `SMT(Auto): RB1!, HO1!`;
  - último PL / PH.

  El estilo "Tabla" anterior sigue disponible.
- **SMT automático con dos activos.**
  - Pares: ES↔NQ/YM, NQ↔ES/YM, CL↔RB/HO, GC↔SI/HG, 6E↔6B/DX, EURUSD↔GBPUSD/DXY, BTC↔ETH, etc.
  - Para el DXY se tiene en cuenta que la correlación es inversa.
  - Se pueden indicar dos activos a mano.
  - La PSP se marca si diverge cualquiera de los dos activos.
- **Protected swings estilo TTrades.**
  - Un punto rojo sobre el máximo protegido (verde bajo el mínimo).
  - Una línea del mismo color en el nivel CISD que lo confirmó.
  - El estilo de línea extendida sigue como opción.
- **Liquidez.** Líneas negras en los máximos y mínimos de swing aún sin barrer. Se detienen en la vela que barre el nivel.
- **Equilibrio (50 %) de C2.** Línea punteada desde la apertura de la vela actual hasta las velas HTF de la derecha.
- **Colores por defecto:**
  - velas HTF bajistas en negro;
  - línea PSP en naranja;
  - las temporalidades se escriben 1D, 1W, 1M.

## Niveles diarios (tweet de TTrades: "the only levels you need everyday")

Grupo **"Niveles diarios (PDH / PDL / EQ / DO / ADR)"**. Solo funciona en gráficos menores que 1D.

**Niveles que se dibujan:**
- **PDH / PDL**: máximo y mínimo del día anterior (línea continua).
- **PD EQ**: equilibrio del día anterior, (PDH + PDL) / 2 (línea discontinua).
- **DO**: apertura diaria (línea punteada).
- **ADR** (opcional): rango medio de los últimos N días, proyectado como mínimo del día + ADR y máximo del día − ADR.

**Corte del día:** a la hora NY del grupo Temporalidad (18:00 por defecto), o según la sesión del símbolo.

**Dashboard: escenario del día** (es una guía, no una señal):
- *Continuación*: PD EQ → PDH o PD EQ → PDL, según el lado del equilibrio en que esté el precio.
- *Reversión*: se barre el PDH y se cierra por debajo → PDH → PD EQ. Simétrico con el PDL.
- *Mecha desde la DO*: cuánto se ha alejado el precio de la apertura hacia arriba y hacia abajo, en % del ADR.
