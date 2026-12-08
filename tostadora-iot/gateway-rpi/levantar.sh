#!/bin/bash
# Relanzar el sistema a mano despues de un apagado o corte de energia (procedimiento documentado, P3).
# Uso:  sudo ./levantar.sh
set -u
[ "$EUID" -eq 0 ] || { echo "Ejecuta con sudo: sudo ./levantar.sh"; exit 1; }
echo "1) Broker";            systemctl start mosquitto
echo "2) Suscriptor MQTT -> SQLite";  systemctl start tostadora-subscriber
echo "3) Pagina web";        systemctl start tostadora-web
echo "4) Publicador ThingSpeak";      systemctl start tostadora-thingspeak
sleep 3
DIR="$(cd "$(dirname "$0")" && pwd)"
[ -x "$DIR/verificar.sh" ] && "$DIR/verificar.sh" || /opt/tostadora-gateway/verificar.sh
