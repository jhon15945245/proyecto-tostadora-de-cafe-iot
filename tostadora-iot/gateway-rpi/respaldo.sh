#!/bin/bash
# Respaldo diario de SQLite (E5). Copia consistente con .backup y retencion de 14 dias.
set -euo pipefail
DB="${DB_PATH:-/opt/tostadora-gateway/tostadora.db}"
DEST="${BACKUP_DIR:-/opt/tostadora-gateway/respaldos}"
DIAS="${RETENCION_DIAS:-14}"
mkdir -p "$DEST"
sqlite3 "$DB" ".backup '$DEST/tostadora_$(date -u +%Y%m%d_%H%M%S).db'"
find "$DEST" -name 'tostadora_*.db' -mtime +"$DIAS" -delete
