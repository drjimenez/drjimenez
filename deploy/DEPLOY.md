# Despliegue en un VPS, paso a paso

Tiempo: unos 15 minutos. Coste: 4–6 USD al mes.

## 1. Crear el VPS

Cualquier proveedor sirve. Dos opciones sencillas:

| Proveedor | Plan | Precio aprox. |
|---|---|---|
| Hetzner Cloud | CX22 (2 vCPU, 4 GB) | ~4,5 € / mes |
| DigitalOcean | Basic Droplet 2 GB | ~12 $ / mes (el de 1 GB, 6 $, basta sin modo demo) |

Al crearlo, elige:
- **Sistema:** Ubuntu 24.04.
- **Ubicación:** EE. UU. Este (Virginia o Nueva York) para estar cerca de CME y de TradingView. Si no hay, cualquiera.
- **Acceso:** contraseña de root o clave SSH (el proveedor te explica cómo).

Apunta la **IP pública** del servidor.

## 2. Conectarte desde el Mac

Abre la app **Terminal** y escribe (cambia la IP):

```bash
ssh root@203.0.113.10
```

La primera vez pregunta si confías en el servidor: escribe `yes`. Luego pide la contraseña, si usas contraseña.

## 3. Instalar con un solo comando

Ya dentro del servidor:

```bash
curl -fsSL https://raw.githubusercontent.com/drjimenez/drjimenez/claude/festive-noether-gcmce3/deploy/install.sh | bash
```

El script instala Docker, abre los puertos 22/80/443, descarga el código, genera claves aleatorias, arranca el
servidor y obtiene el certificado HTTPS. Al terminar muestra un recuadro con:

- la **URL del dashboard** con tu clave,
- la **URL del webhook** y el **secreto** para TradingView,
- el **tema de ntfy** para las notificaciones.

**Guárdalos** (por ejemplo en Notas del iPhone). Están también en `/opt/senales/.env`.

Variantes:
- **Con dominio propio:** crea un registro A que apunte a la IP y usa
  `curl -fsSL …/install.sh | DOMAIN=senales.tudominio.com bash`.
  Sin dominio, el script usa `IP-CON-GUIONES.sslip.io`, que es gratis y también tiene HTTPS.
- **Modo demo** (repite días reales para ver el dashboard en marcha sin TradingView): `… | DEMO=1 bash`.
  La primera vez descarga ~5 años de datos (unos minutos). Necesita 2 GB de RAM. Para volver a modo real,
  cambia `DEMO=1` por `DEMO=0` en `/opt/senales/.env` y ejecuta `cd /opt/senales && docker compose up -d`.

## 4. iPhone y Mac

1. Abre la URL del dashboard en **Safari** del iPhone.
2. Toca **Compartir → Añadir a pantalla de inicio**. Queda como una app.
3. En el Mac, abre la misma URL en Safari (Archivo → Añadir al Dock) o en Chrome (Instalar).
4. Instala la app **ntfy** en el iPhone → **+** → pega el tema (lo que va después de `https://ntfy.sh/`).
   Así recibes las señales aunque el dashboard esté cerrado.

## 5. TradingView

Necesitas un plan con **webhooks** y **datos de CME en tiempo real**.

1. Abre un gráfico de **1 minuto** de `MNQ1!`.
2. En el Pine Editor pega `signals/pine/tv_bar_feed.pine` → Guardar → Añadir al gráfico.
3. En los ajustes del indicador, pon tu **secreto del webhook**.
4. Crea una alerta:
   - **Condición:** *Feed de velas → servidor de señales* → *Cualquier llamada a la función alert()*.
   - **Caducidad:** la máxima posible (renuévala cuando caduque).
   - **Notificaciones:** activa **Webhook URL** y pega `https://TU-DOMINIO/api/bar`.
5. Opcional: repite con `MES1!` y `MGC1!` en otros gráficos para ver su score.

**Comprobación:** en horario de mercado (desde las 08:00 ET), el precio de MNQ en el dashboard se actualiza cada
minuto y el indicador de conexión dice **En vivo**.

## 6. Mantenimiento

| Tarea | Comando (en el servidor) |
|---|---|
| Actualizar a la última versión | `bash /opt/senales/deploy/update.sh` |
| Ver si está en marcha | `cd /opt/senales && docker compose ps` |
| Ver los registros | `cd /opt/senales && docker compose logs -f --tail 50` |
| Cambiar riesgo o notificaciones | editar `/opt/senales/.env` y `docker compose up -d` |
| Reiniciar | `cd /opt/senales && docker compose restart` |

El servidor arranca solo si el VPS se reinicia. Las señales y la historia se guardan en un volumen de Docker.

## 7. Problemas frecuentes

- **El HTTPS no responde al terminar:** el certificado puede tardar 1–2 minutos más. Revisa
  `docker compose logs caddy`. Comprueba que el firewall del proveedor (además de ufw) permite los puertos 80 y 443.
- **El dashboard pide clave:** usa la URL completa con `?token=…`. Se guarda en el dispositivo la primera vez.
- **No llegan velas:** revisa en TradingView el registro de la alerta y en el servidor
  `docker compose logs app | grep /api/bar`. Un 401 significa que el secreto del indicador no coincide con `WEBHOOK_SECRET`.
- **El repositorio es público:** el código y la investigación se pueden ver, pero tus claves no, porque están solo en
  `.env` dentro del VPS.
