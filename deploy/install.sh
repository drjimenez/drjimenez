#!/usr/bin/env bash
# Instalación del servidor de señales en un VPS Ubuntu 22.04/24.04 (como root).
#   curl -fsSL https://raw.githubusercontent.com/drjimenez/drjimenez/claude/festive-noether-gcmce3/deploy/install.sh | bash
# Opciones (variables de entorno antes de "bash"):
#   DOMAIN=senales.midominio.com   usa tu dominio (su registro A debe apuntar a la IP del VPS)
#   DEMO=1                         arranca en modo demo (repite días históricos; descarga ~5 años la 1.ª vez)
set -euo pipefail

REPO="https://github.com/drjimenez/drjimenez.git"
BRANCH="${BRANCH:-claude/festive-noether-gcmce3}"
DIR=/opt/senales

[ "$(id -u)" -eq 0 ] || { echo "Ejecuta como root (sudo -i)"; exit 1; }

echo "==> Paquetes base y Docker"
apt-get update -qq
apt-get install -y -qq git curl openssl ufw >/dev/null
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh >/dev/null
fi
systemctl enable --now docker >/dev/null

echo "==> Cortafuegos (22, 80, 443)"
ufw allow 22/tcp >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null

echo "==> Código"
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch -q origin "$BRANCH" && git -C "$DIR" checkout -q "$BRANCH" && git -C "$DIR" reset -q --hard "origin/$BRANCH"
else
  git clone -q --branch "$BRANCH" "$REPO" "$DIR"
fi
cd "$DIR"

echo "==> Configuración (.env)"
if [ ! -f .env ]; then
  IP=$(curl -fsS https://api.ipify.org || curl -fsS https://ifconfig.me)
  DOMAIN="${DOMAIN:-${IP//./-}.sslip.io}"
  cat > .env <<ENV
DOMAIN=$DOMAIN
SIGNALS_TOKEN=$(openssl rand -hex 16)
WEBHOOK_SECRET=$(openssl rand -hex 16)
RISK_USD=200
NTFY_URL=https://ntfy.sh/senales-$(openssl rand -hex 8)
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
DEMO=${DEMO:-0}
ENV
  chmod 600 .env
else
  echo "   .env ya existe: se conserva"
fi
set -a; . ./.env; set +a

echo "==> Construyendo y arrancando (puede tardar 2-3 min)"
docker compose up -d --build

echo "==> Esperando HTTPS en https://$DOMAIN ..."
for i in $(seq 1 60); do
  if curl -fsS "https://$DOMAIN/api/health" >/dev/null 2>&1; then OK=1; break; fi
  sleep 5
done

cat <<INFO

============================================================
 Servidor de señales ${OK:+LISTO}${OK:-ARRANCADO (HTTPS aún no responde: revisa 'docker compose logs caddy')}

 Dashboard (ábrelo en Safari del iPhone y "Añadir a pantalla de inicio"):
   https://$DOMAIN/?token=$SIGNALS_TOKEN

 TradingView (alerta del indicador tv_bar_feed.pine):
   Webhook URL:  https://$DOMAIN/api/bar
   Secreto:      $WEBHOOK_SECRET

 Notificaciones: instala la app "ntfy" y suscríbete a:
   $NTFY_URL

 Guarda estos datos. Están en $DIR/.env
 Actualizar:  bash $DIR/deploy/update.sh
============================================================
INFO
