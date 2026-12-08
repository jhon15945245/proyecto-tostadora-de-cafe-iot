#!/usr/bin/env python3
"""Publicador SQLite -> ThingSpeak. Es un PROCESO APARTE del suscriptor MQTT.

Como funciona
  * La cola vive en SQLite: lecturas.ts_enviado IS NULL = pendiente. Una lectura se
    marca como publicada SOLO despues de que ThingSpeak responde HTTP 202 (P1).
  * Publica en orden con bulk_update.json (HTTPS), hasta 960 registros por lote y
    minimo 15 s entre lotes, con created_at = hora de origen del RTC del ESP32 (T2, T3).
  * Si no hay Internet o el servidor falla: no se cae, reintenta con espera creciente
    (15, 30, 60 ... 300 s) y al volver envia todo lo acumulado (P2).
  * Al reiniciar la Raspberry reanuda desde las filas pendientes; no usa la hora de
    la Raspberry para nada (solo ts_origen), asi que funciona aunque arranque sin hora (P3).
  * Si el suscriptor MQTT sigue recibiendo sin Internet: este proceso es independiente (P4).

Configuracion (variables de entorno, /etc/tostadora-gateway.env; la clave NO va en el codigo):
  THINGSPEAK_CHANNEL_ID, THINGSPEAK_API_KEY (Write API Key), DB_PATH,
  THINGSPEAK_INTERVALO_S (>= 15), THINGSPEAK_LOTE (<= 960)
"""
import http.client
import json
import logging
import os
import signal
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import gwdb

BASE = Path(__file__).resolve().parent
DB_PATH = os.environ.get("DB_PATH", str(BASE / "tostadora.db"))
API_KEY = os.environ.get("THINGSPEAK_API_KEY", "").strip()
CANAL = os.environ.get("THINGSPEAK_CHANNEL_ID", "").strip()
URL_BASE = os.environ.get("THINGSPEAK_URL", "https://api.thingspeak.com").rstrip("/")
INTERVALO_S = max(15, int(os.environ.get("THINGSPEAK_INTERVALO_S", "15")))
LOTE_MAX = min(960, max(1, int(os.environ.get("THINGSPEAK_LOTE", "960"))))
TIMEOUT_S = 15
ESPERA_MAX_S = 300

# Campo de ThingSpeak -> columna de SQLite. Debe coincidir con los nombres del canal (README).
CAMPOS = [("field1", "temp_c"), ("field2", "setpoint_c"), ("field3", "heat_pct"),
          ("field4", "estado"), ("field5", "fan_rpm"), ("field6", "prox")]
COLUMNAS = ["id", "ts_origen"] + [c for _, c in CAMPOS]

log = logging.getLogger("thingspeak")


def armar_cuerpo(filas, api_key):
    updates = []
    for f in filas:
        u = {"created_at": datetime.fromtimestamp(f["ts_origen"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S +0000")}
        for campo, col in CAMPOS:
            if f[col] is not None:
                u[campo] = f[col]
        updates.append(u)
    return json.dumps({"write_api_key": api_key, "updates": updates}).encode()


def publicar_lote(filas, api_key, canal, url_base=URL_BASE, timeout=TIMEOUT_S):
    """Envia un lote. Devuelve (resultado, detalle, retry_after_s).

    resultado: ok (200/202) | limite (429) | auth (401/403) | rechazo (400/422, o 0 = rechazado)
               | red (timeout, sin Internet, 5xx)
    """
    req = urllib.request.Request(
        f"{url_base}/channels/{canal}/bulk_update.json", data=armar_cuerpo(filas, api_key),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            codigo, cuerpo = r.status, r.read().decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as e:
        codigo, cuerpo = e.code, ""
        retry = e.headers.get("Retry-After")
        if codigo == 429:
            return "limite", "HTTP 429 (demasiadas peticiones)", int(retry) if retry and retry.isdigit() else None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        return "red", f"sin respuesta: {e}", None
    if codigo in (200, 202):
        if cuerpo == "0":                                   # estilo update: entry_id 0 = rechazado
            return "rechazo", "respuesta 0 (rechazado)", None
        try:
            if json.loads(cuerpo).get("success") is False:
                return "rechazo", "success=false", None
        except (ValueError, AttributeError):
            pass
        return "ok", f"HTTP {codigo}", None
    if codigo in (401, 403):
        return "auth", f"HTTP {codigo} (clave o canal incorrectos)", None
    if codigo in (400, 422):
        return "rechazo", f"HTTP {codigo}", None
    return "red", f"HTTP {codigo}", None


class Publicador:
    """Un ciclo = paso(): intenta un lote y devuelve cuantos segundos esperar (siempre >= 15)."""

    def __init__(self, conn, publicar, ahora=time.time, intervalo=INTERVALO_S, lote_max=LOTE_MAX):
        self.conn, self.publicar, self.ahora = conn, publicar, ahora
        self.intervalo, self.lote_max = intervalo, lote_max
        self.lote_actual = lote_max
        self.fallos = 0
        conn.row_factory = sqlite3.Row

    def siguiente_lote(self):
        return self.conn.execute(
            f"SELECT {', '.join(COLUMNAS)} FROM lecturas WHERE ts_enviado IS NULL "
            "ORDER BY ts_origen, seq LIMIT ?", (self.lote_actual,)).fetchall()

    def pendientes(self):
        return self.conn.execute("SELECT COUNT(*) FROM lecturas WHERE ts_enviado IS NULL").fetchone()[0]

    def marcar(self, ids, valor):
        with self.conn:   # una transaccion: o se marcan todas o ninguna
            self.conn.executemany("UPDATE lecturas SET ts_enviado = ? WHERE id = ? AND ts_enviado IS NULL",
                                  [(valor, i) for i in ids])

    def estado(self, estado, detalle="", ok=False):
        ahora = int(self.ahora())
        with self.conn:
            self.conn.execute(
                "INSERT INTO sync_estado (id, estado, detalle, ultimo_ok, actualizado) VALUES (1, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET estado = excluded.estado, detalle = excluded.detalle, "
                "ultimo_ok = COALESCE(excluded.ultimo_ok, sync_estado.ultimo_ok), actualizado = excluded.actualizado",
                (estado, detalle, ahora if ok else None, ahora))

    def paso(self):
        lote = self.siguiente_lote()
        if not lote:
            self.fallos = 0
            self.estado("al_dia", "sin pendientes")
            return self.intervalo
        resultado, detalle, retry = self.publicar(lote)
        if resultado == "ok":
            # Se marca como enviado SOLO ahora, con la respuesta exitosa en la mano (P1).
            self.marcar([f["id"] for f in lote], max(int(self.ahora()), 1))
            self.fallos, self.lote_actual = 0, self.lote_max
            quedan = self.pendientes()
            self.estado("publicando" if quedan else "al_dia", f"lote de {len(lote)} confirmado ({detalle})", ok=True)
            log.info("lote de %d registros confirmado (%s); pendientes: %d", len(lote), detalle, quedan)
            return self.intervalo
        if resultado == "rechazo":
            if len(lote) > 1:        # aislar el registro malo: lotes cada vez mas chicos
                self.lote_actual = max(1, len(lote) // 2)
                log.warning("lote rechazado (%s); se reintenta con lotes de %d", detalle, self.lote_actual)
                self.estado("reintentando", f"lote rechazado: {detalle}")
            else:
                self.marcar([lote[0]["id"]], gwdb.RECHAZADO)
                log.error("registro id=%s rechazado por ThingSpeak (%s); se omite", lote[0]["id"], detalle)
                self.estado("reintentando", f"registro rechazado y omitido: {detalle}")
                self.lote_actual = self.lote_max
            return self.intervalo
        if resultado == "auth":
            log.error("ThingSpeak rechazo las credenciales (%s). Revisa THINGSPEAK_API_KEY y THINGSPEAK_CHANNEL_ID.", detalle)
            self.estado("clave_invalida", detalle)
            return ESPERA_MAX_S
        self.fallos += 1             # red caida, timeout, 5xx o 429: espera creciente
        espera = min(ESPERA_MAX_S, self.intervalo * 2 ** (self.fallos - 1))
        if resultado == "limite" and retry:
            espera = max(espera, min(retry, 3600))
        log.warning("no se pudo publicar (%s); reintento %d en %d s", detalle, self.fallos, espera)
        self.estado("limite" if resultado == "limite" else "reintentando", detalle)
        return espera


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = gwdb.abrir_escritura(DB_PATH)
    if not API_KEY or not CANAL:
        log.warning("ThingSpeak sin configurar (faltan THINGSPEAK_API_KEY y THINGSPEAK_CHANNEL_ID): "
                    "el publicador no arranca. Usa configurar_thingspeak.sh")
        Publicador(conn, None).estado("sin_configurar", "faltan THINGSPEAK_CHANNEL_ID y THINGSPEAK_API_KEY")
        return 0
    pub = Publicador(conn, lambda lote: publicar_lote(lote, API_KEY, CANAL))
    parar = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: parar.set())
    signal.signal(signal.SIGINT, lambda *_: parar.set())
    log.info("publicador activo: canal %s, lotes de hasta %d, minimo %d s entre lotes", CANAL, LOTE_MAX, INTERVALO_S)
    while not parar.is_set():
        try:
            espera = pub.paso()
        except sqlite3.Error as e:   # base bloqueada u ocupada: no se cae
            log.warning("SQLite ocupada o con error (%s); reintento en %d s", e, INTERVALO_S)
            espera = INTERVALO_S
        parar.wait(espera)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
