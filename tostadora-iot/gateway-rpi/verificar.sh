#!/bin/bash
# Verificacion rapida del gateway (integridad, conteos, huecos, duplicados, cola y servicios).
# Uso:  ./verificar.sh        (sirve tambien para comprobar tras apagar la Raspberry: P3)
DB="${DB_PATH:-/opt/tostadora-gateway/tostadora.db}"
q() { sqlite3 -header -column "$DB" "$1"; }
echo "== Integridad de la base ==";  sqlite3 "$DB" "PRAGMA integrity_check;"
echo; echo "== Conteos ==";  q "SELECT COUNT(*) AS total, MIN(seq) AS seq_min, MAX(seq) AS seq_max,
  SUM(ts_enviado IS NULL) AS pendientes, SUM(ts_enviado > 0) AS publicadas,
  SUM(ts_enviado = 0) AS omitidas, SUM(ts_enviado = -1) AS rechazadas FROM lecturas;"
echo; echo "== Huecos en seq (debe dar 0) =="; q "SELECT COUNT(*) AS huecos FROM (SELECT seq, LAG(seq) OVER (PARTITION BY device_id ORDER BY seq) AS p FROM lecturas) WHERE p IS NOT NULL AND seq - p > 1;"
echo; echo "== Duplicados (debe estar vacio) =="; q "SELECT device_id, seq, COUNT(*) AS veces FROM lecturas GROUP BY device_id, seq HAVING COUNT(*) > 1;"
echo; echo "== Retraso ESP32 -> Raspberry (s) =="; q "SELECT ROUND(AVG(ts_recepcion - ts_origen), 1) AS promedio, MAX(ts_recepcion - ts_origen) AS maximo FROM lecturas;"
echo; echo "== Publicador ThingSpeak =="; q "SELECT estado, detalle, datetime(ultimo_ok, 'unixepoch') AS ultimo_ok_utc FROM sync_estado;"
echo; echo "== Servicios =="
for s in mosquitto tostadora-subscriber tostadora-web tostadora-thingspeak; do printf '%-24s %s\n' "$s" "$(systemctl is-active $s 2>/dev/null)"; done
