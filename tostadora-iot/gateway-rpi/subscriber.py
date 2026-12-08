#!/usr/bin/env python3
"""Suscriptor MQTT -> SQLite (gateway de la tostadora).

Valida cada trama, descarta y registra las invalidas sin caerse, y guarda las
validas con INSERT OR IGNORE (UNIQUE(device_id, seq)) para que un duplicado de
QoS 1 no repita la fila.
"""
import json
import logging
import os
import signal
import sqlite3
import time
from pathlib import Path

import thingspeak

BASE = Path(__file__).resolve().parent
HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = int(os.environ.get("MQTT_PORT", "1883"))
USER = os.environ.get("MQTT_USER", "gateway")
PASS = os.environ.get("MQTT_PASS", "")
DB_PATH = os.environ.get("DB_PATH", str(BASE / "tostadora.db"))
CLIENT_ID = "gateway-rpi"

TOPIC_DATOS = "tostadora/+/datos"
TOPIC_ESTADO = "tostadora/+/estado"

log = logging.getLogger("subscriber")
SUBIDA = None   # subida opcional a ThingSpeak (se activa en main si hay clave)


class TramaInvalida(ValueError):
    pass


def _es_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _es_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validar(payload: bytes, device_topic: str) -> dict:
    """Devuelve la trama validada o lanza TramaInvalida."""
    try:
        d = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise TramaInvalida(f"no es JSON valido ({e})")
    if not isinstance(d, dict):
        raise TramaInvalida("el JSON no es un objeto")

    for campo in ("v", "device_id", "seq", "ts", "temp_c"):
        if campo not in d:
            raise TramaInvalida(f"falta el campo '{campo}'")
    if d["v"] != 1:
        raise TramaInvalida(f"version de esquema no soportada: {d['v']!r}")
    if not isinstance(d["device_id"], str) or not d["device_id"]:
        raise TramaInvalida("device_id invalido")
    if d["device_id"] != device_topic:
        raise TramaInvalida(f"device_id '{d['device_id']}' no coincide con el topic '{device_topic}'")
    if not _es_int(d["seq"]) or d["seq"] < 0:
        raise TramaInvalida("seq debe ser un entero >= 0")
    if not _es_int(d["ts"]) or d["ts"] <= 0:
        raise TramaInvalida("ts debe ser un epoch UTC entero > 0")
    if not _es_num(d["temp_c"]) or not (-60 <= d["temp_c"] <= 1100):
        raise TramaInvalida("temp_c fuera de rango")

    opc_int = {"t_s": (0, 10**7), "heat_pct": (0, 100), "estado": (0, 7), "prox": (0, 1), "fan_rpm": (0, 20000)}
    for campo, (lo, hi) in opc_int.items():
        if campo in d and d[campo] is not None:
            if not _es_int(d[campo]) or not (lo <= d[campo] <= hi):
                raise TramaInvalida(f"{campo} invalido")
    if "setpoint_c" in d and d["setpoint_c"] is not None:
        if not _es_num(d["setpoint_c"]) or not (-60 <= d["setpoint_c"] <= 1100):
            raise TramaInvalida("setpoint_c fuera de rango")
    if "perfil" in d and d["perfil"] is not None:
        if not isinstance(d["perfil"], str) or len(d["perfil"]) > 32:
            raise TramaInvalida("perfil invalido")

    if abs(d["ts"] - time.time()) > 86400:
        log.warning("ts_origen se aleja mas de 1 dia de la hora de la Raspberry (seq=%s): revisar el RTC o el NTP", d["seq"])
    return d


def abrir_bd(path=DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10)
    conn.executescript((BASE / "schema.sql").read_text(encoding="utf-8"))
    return conn


def guardar(conn: sqlite3.Connection, d: dict, ahora=None) -> bool:
    """True si se inserto una fila nueva; False si era un duplicado."""
    ahora = int(ahora if ahora is not None else time.time())
    with conn:  # una transaccion por mensaje
        cur = conn.execute(
            """INSERT OR IGNORE INTO lecturas
               (device_id, seq, ts_origen, ts_recepcion, t_s, temp_c, setpoint_c,
                heat_pct, estado, prox, fan_rpm, perfil)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (d["device_id"], d["seq"], d["ts"], ahora, d.get("t_s"), float(d["temp_c"]),
             d.get("setpoint_c"), d.get("heat_pct"), d.get("estado"), d.get("prox"),
             d.get("fan_rpm"), d.get("perfil")),
        )
        conn.execute(
            """INSERT INTO nodos (device_id, estado, last_seen) VALUES (?, 'online', ?)
               ON CONFLICT(device_id) DO UPDATE SET estado = 'online', last_seen = excluded.last_seen""",
            (d["device_id"], ahora),
        )
    return cur.rowcount == 1


def guardar_estado(conn: sqlite3.Connection, device_id: str, estado: str, ahora=None):
    if estado not in ("online", "offline"):
        raise TramaInvalida(f"estado desconocido: {estado!r}")
    ahora = int(ahora if ahora is not None else time.time())
    with conn:
        conn.execute(
            """INSERT INTO nodos (device_id, estado, last_seen) VALUES (?, ?, ?)
               ON CONFLICT(device_id) DO UPDATE SET estado = excluded.estado, last_seen = excluded.last_seen""",
            (device_id, estado, ahora),
        )


def procesar_mensaje(conn, topic: str, payload: bytes):
    """Logica pura (sin red) para poder probarla sin broker."""
    partes = topic.split("/")
    if len(partes) != 3 or partes[0] != "tostadora":
        log.warning("topic inesperado: %s", topic)
        return
    nodo, tipo = partes[1], partes[2]
    try:
        if tipo == "datos":
            d = validar(payload, nodo)
            if guardar(conn, d):
                log.info("guardado %s seq=%d temp=%.1f", nodo, d["seq"], d["temp_c"])
                if SUBIDA:
                    SUBIDA.ofrecer(d)
            else:
                log.info("duplicado ignorado %s seq=%d", nodo, d["seq"])
        elif tipo == "estado":
            guardar_estado(conn, nodo, payload.decode("utf-8", "replace").strip())
            log.info("estado de %s: %s", nodo, payload.decode("utf-8", "replace").strip())
    except TramaInvalida as e:
        log.warning("trama descartada en %s: %s | payload=%r", topic, e, payload[:200])
    except sqlite3.Error as e:
        log.error("error de SQLite en %s: %s", topic, e)


def main():
    import paho.mqtt.client as mqtt

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = abrir_bd()

    global SUBIDA
    SUBIDA = thingspeak.desde_entorno()
    if SUBIDA:
        SUBIDA.iniciar()
    else:
        log.info("ThingSpeak desactivado (no hay THINGSPEAK_API_KEY)")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID, clean_session=False)
    client.username_pw_set(USER, PASS)
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    def on_connect(c, userdata, flags, reason_code, properties):
        if reason_code != 0:
            log.error("el broker rechazo la conexion: %s", reason_code)
            return
        log.info("conectado al broker %s:%d", HOST, PORT)
        c.subscribe([(TOPIC_DATOS, 1), (TOPIC_ESTADO, 1)])

    def on_disconnect(c, userdata, flags, reason_code, properties):
        log.warning("desconectado del broker (%s); se reintenta solo", reason_code)

    def on_message(c, userdata, msg):
        try:
            procesar_mensaje(conn, msg.topic, msg.payload)
        except Exception:  # nada debe tumbar al suscriptor
            log.exception("error inesperado procesando %s", msg.topic)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    signal.signal(signal.SIGTERM, lambda *a: client.disconnect())
    client.connect_async(HOST, PORT, keepalive=30)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
