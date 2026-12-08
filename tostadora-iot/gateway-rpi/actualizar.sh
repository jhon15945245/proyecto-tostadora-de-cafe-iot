#!/bin/bash
# Actualiza un gateway YA instalado (no toca Mosquitto, claves ni la base de datos de lecturas).
# Uso, desde esta carpeta:  sudo ./actualizar.sh
set -euo pipefail
[ "$EUID" -eq 0 ] || { echo "Ejecuta con sudo: sudo ./actualizar.sh"; exit 1; }
USUARIO="${SUDO_USER:-pi}"
ORIGEN="$(cd "$(dirname "$0")" && pwd)"
DESTINO=/opt/tostadora-gateway
[ -d "$DESTINO" ] || { echo "No existe $DESTINO: es una instalacion nueva, usa sudo ./instalar.sh"; exit 1; }

echo "== 1/5 Copia de seguridad de la base antes de migrar =="
mkdir -p "$DESTINO/respaldos"
if [ -f "$DESTINO/tostadora.db" ]; then
  sqlite3 "$DESTINO/tostadora.db" ".backup '$DESTINO/respaldos/pre_actualizacion_$(date -u +%Y%m%d_%H%M%S).db'"
fi

echo "== 2/5 Detener la pagina y el suscriptor (el ESP32 conserva los datos en su SD) =="
systemctl stop tostadora-web tostadora-subscriber tostadora-thingspeak 2>/dev/null || true

echo "== 3/5 Copiar archivos y dependencias =="
cp "$ORIGEN"/{subscriber.py,app.py,gwdb.py,thingspeak_worker.py,schema.sql,respaldo.sh,requirements.txt} "$DESTINO"/
rm -f "$DESTINO/thingspeak.py"            # borrador anterior, reemplazado por thingspeak_worker.py
chmod +x "$DESTINO/respaldo.sh"
"$DESTINO/venv/bin/pip" install --quiet paho-mqtt flask
"$DESTINO/venv/bin/pip" install --quiet luma.oled || echo "(luma.oled no se instalo: la OLED queda desactivada)"
chown -R "$USUARIO":"$USUARIO" "$DESTINO"

echo "== 4/5 Migrar la base (agrega la cola de publicacion) =="
sudo -u "$USUARIO" env DB_PATH="$DESTINO/tostadora.db" "$DESTINO/venv/bin/python" -c \
  "import sys; sys.path.insert(0, '$DESTINO'); import gwdb, os; gwdb.abrir_escritura(os.environ['DB_PATH']).close(); print('esquema al dia')"

echo "== 5/5 Servicios =="
for s in tostadora-subscriber tostadora-web tostadora-thingspeak; do
  sed -e "s|__USUARIO__|$USUARIO|g" -e "s|__DIR__|$DESTINO|g" "$ORIGEN/systemd/$s.service" > "/etc/systemd/system/$s.service"
done
systemctl daemon-reload
systemctl enable --now tostadora-subscriber tostadora-web tostadora-thingspeak

echo
echo "Listo. Siguiente: sudo ./configurar_thingspeak.sh   (ID del canal y Write API Key)"
echo "Comprobar:        ./verificar.sh"
echo "Pagina:           http://$(hostname -I | awk '{print $1}'):5000"
