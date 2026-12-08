#!/bin/bash
# Instala el gateway en la Raspberry Pi. Ejecutar desde esta carpeta:  sudo ./instalar.sh
set -euo pipefail

[ "$EUID" -eq 0 ] || { echo "Ejecuta con sudo: sudo ./instalar.sh"; exit 1; }
USUARIO="${SUDO_USER:-pi}"
ORIGEN="$(cd "$(dirname "$0")" && pwd)"
DESTINO=/opt/tostadora-gateway

echo "== 1/6 Paquetes =="
apt-get update
apt-get install -y mosquitto mosquitto-clients python3-venv sqlite3

echo "== 2/6 Archivos y entorno Python =="
mkdir -p "$DESTINO"
cp "$ORIGEN"/{subscriber.py,app.py,gwdb.py,thingspeak_worker.py,schema.sql,respaldo.sh,requirements.txt} "$DESTINO"/
chmod +x "$DESTINO/respaldo.sh"
[ -d "$DESTINO/venv" ] || python3 -m venv "$DESTINO/venv"
"$DESTINO/venv/bin/pip" install --quiet paho-mqtt flask
"$DESTINO/venv/bin/pip" install --quiet luma.oled || echo "(luma.oled no se instalo: la OLED de la Raspberry queda desactivada)"
chown -R "$USUARIO":"$USUARIO" "$DESTINO"

echo "== 3/6 Mosquitto (usuarios, ACL y configuracion) =="
read -r -s -p "Contrasena para el usuario MQTT 'esp32' (sin comillas ni espacios): " PASS_ESP; echo
read -r -s -p "Contrasena para el usuario MQTT 'gateway' (sin comillas ni espacios): " PASS_GW; echo
[ -f /etc/mosquitto/mosquitto.conf.orig ] || cp /etc/mosquitto/mosquitto.conf /etc/mosquitto/mosquitto.conf.orig
cp "$ORIGEN/mosquitto/mosquitto.conf" /etc/mosquitto/mosquitto.conf
cp "$ORIGEN/mosquitto/acl" /etc/mosquitto/acl
rm -f /etc/mosquitto/passwd
mosquitto_passwd -c -b /etc/mosquitto/passwd gateway "$PASS_GW"
mosquitto_passwd -b /etc/mosquitto/passwd esp32 "$PASS_ESP"
chown root:mosquitto /etc/mosquitto/passwd /etc/mosquitto/acl
chmod 640 /etc/mosquitto/passwd /etc/mosquitto/acl
systemctl enable mosquitto
systemctl restart mosquitto

echo "== 4/6 Variables del servicio =="
cat > /etc/tostadora-gateway.env <<ENV
MQTT_HOST=localhost
MQTT_PORT=1883
MQTT_USER=gateway
MQTT_PASS=$PASS_GW
DB_PATH=$DESTINO/tostadora.db
OLED=0
ENV
chown root:"$USUARIO" /etc/tostadora-gateway.env
chmod 640 /etc/tostadora-gateway.env

echo "== 5/6 Servicios systemd =="
for s in tostadora-subscriber tostadora-web tostadora-thingspeak; do
  sed -e "s|__USUARIO__|$USUARIO|g" -e "s|__DIR__|$DESTINO|g" "$ORIGEN/systemd/$s.service" > "/etc/systemd/system/$s.service"
done
systemctl daemon-reload
systemctl enable --now tostadora-subscriber tostadora-web tostadora-thingspeak

echo "== 6/6 Respaldo diario y hora (NTP) =="
echo "0 3 * * * $USUARIO DB_PATH=$DESTINO/tostadora.db $DESTINO/respaldo.sh" > /etc/cron.d/tostadora-respaldo
chmod 644 /etc/cron.d/tostadora-respaldo
timedatectl set-ntp true || true

echo
echo "Listo. Comprueba con:"
echo "  systemctl status mosquitto tostadora-subscriber tostadora-web tostadora-thingspeak"
echo "  ThingSpeak: sudo ./configurar_thingspeak.sh   (pide el ID del canal y la Write API Key)"
echo "  Pagina web:  http://$(hostname -I | awk '{print $1}'):5000"
echo "IP de esta Raspberry (va en MQTT_BROKER_URL del ESP32): $(hostname -I | awk '{print $1}')"
