#!/usr/bin/env python3
"""Simula al ESP32 para probar el gateway SIN el ESP32.

Uso:  python3 probar_publicador.py --password CLAVE_ESP32 [--host localhost] [--seq-inicial 1]
Envia: 3 tramas validas, 1 duplicada, 1 malformada, 1 con campo faltante y 1 con device_id ajeno.
Despues revisa:  sqlite3 /opt/tostadora-gateway/tostadora.db "SELECT device_id, seq, temp_c FROM lecturas"
"""
import argparse
import json
import time

import paho.mqtt.client as mqtt

ap = argparse.ArgumentParser()
ap.add_argument("--host", default="localhost")
ap.add_argument("--port", type=int, default=1883)
ap.add_argument("--user", default="esp32")
ap.add_argument("--password", required=True)
ap.add_argument("--device", default="tostadora-01")
ap.add_argument("--seq-inicial", type=int, default=1)
a = ap.parse_args()

c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="prueba-esp32")
c.username_pw_set(a.user, a.password)
c.connect(a.host, a.port, 30)
c.loop_start()
topic = f"tostadora/{a.device}/datos"


def trama(seq, **extra):
    d = {"v": 1, "device_id": a.device, "seq": seq, "ts": int(time.time()), "t_s": seq,
         "temp_c": 180.0 + seq, "setpoint_c": 200.0, "heat_pct": 60, "estado": 3,
         "prox": 0, "fan_rpm": 3000, "perfil": "MEDIO"}
    d.update(extra)
    return d


def enviar(etiqueta, payload):
    info = c.publish(topic, payload if isinstance(payload, (bytes, str)) else json.dumps(payload), qos=1)
    info.wait_for_publish(timeout=5)
    print(f"{etiqueta:<28} -> publicado (PUBACK recibido: {info.is_published()})")


s = a.seq_inicial
c.publish(f"tostadora/{a.device}/estado", "online", qos=1, retain=True).wait_for_publish(5)
for i in range(3):
    enviar(f"valida seq={s + i}", trama(s + i))
enviar(f"DUPLICADA seq={s + 2}", trama(s + 2))
enviar("MALFORMADA (no es JSON)", b"{esto no es json")
enviar("campo faltante (sin temp_c)", {k: v for k, v in trama(s + 10).items() if k != "temp_c"})
enviar("device_id ajeno", trama(s + 11, device_id="otro-nodo"))
time.sleep(1)
c.loop_stop()
c.disconnect()
print("\nEsperado en SQLite: 3 filas nuevas (seq", s, "a", s + 2, "). Las otras 4 se descartan y quedan en el log:")
print("  journalctl -u tostadora-subscriber -n 20 --no-pager")
