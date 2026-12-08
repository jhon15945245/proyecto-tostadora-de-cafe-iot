#!/bin/bash
# Guarda el ID del canal y la Write API Key en /etc/tostadora-gateway.env (fuera del codigo y del repositorio)
# y reinicia el publicador.  Uso:  sudo ./configurar_thingspeak.sh
set -euo pipefail
[ "$EUID" -eq 0 ] || { echo "Ejecuta con sudo: sudo ./configurar_thingspeak.sh"; exit 1; }
ENV=/etc/tostadora-gateway.env
[ -f "$ENV" ] || { echo "No existe $ENV: primero instala el gateway."; exit 1; }
read -r -p "ID del canal de ThingSpeak (solo numeros): " CANAL
read -r -s -p "Write API Key del canal (no se muestra): " CLAVE; echo
[[ "$CANAL" =~ ^[0-9]+$ ]] || { echo "El ID del canal debe ser un numero."; exit 1; }
[[ "$CLAVE" =~ ^[A-Za-z0-9]+$ ]] || { echo "La clave solo lleva letras y numeros."; exit 1; }
sed -i '/^THINGSPEAK_CHANNEL_ID=/d;/^THINGSPEAK_API_KEY=/d' "$ENV"
printf 'THINGSPEAK_CHANNEL_ID=%s\nTHINGSPEAK_API_KEY=%s\n' "$CANAL" "$CLAVE" >> "$ENV"
chmod 640 "$ENV"
systemctl restart tostadora-thingspeak
sleep 3
systemctl is-active tostadora-thingspeak || true
echo "Mira el log con:  journalctl -u tostadora-thingspeak -f"
