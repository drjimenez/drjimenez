#!/usr/bin/env bash
# Descarga la última versión de la rama y reinicia el servidor conservando .env y el estado.
set -euo pipefail
cd /opt/senales
BRANCH=$(git rev-parse --abbrev-ref HEAD)
git fetch -q origin "$BRANCH" && git reset -q --hard "origin/$BRANCH"
docker compose up -d --build
docker compose ps
