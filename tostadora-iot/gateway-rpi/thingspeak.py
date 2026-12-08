"""Subida opcional a ThingSpeak desde el gateway (Raspberry Pi).

Se ejecuta en un hilo aparte: si no hay internet o ThingSpeak rechaza el dato,
el suscriptor MQTT y SQLite siguen funcionando igual. SQLite conserva TODAS las
lecturas; ThingSpeak recibe la muestra mas reciente cada 15 s (limite del plan
gratuito). La clave se lee de la variable de entorno THINGSPEAK_API_KEY.
"""
import logging
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

log = logging.getLogger("thingspeak")

URL = os.environ.get("THINGSPEAK_URL", "https://api.thingspeak.com/update")
INTERVALO_S = max(15, int(os.environ.get("THINGSPEAK_INTERVALO_S", "15")))
USAR_TS_ORIGEN = os.environ.get("THINGSPEAK_TS_ORIGEN", "1") == "1"

# Campo de ThingSpeak -> campo de la trama. Debe coincidir con tu canal.
CAMPOS = [
    ("field1", "temp_c"),
    ("field2", "setpoint_c"),
    ("field3", "heat_pct"),
    ("field4", "estado"),
    ("field5", "fan_rpm"),
    ("field6", "prox"),
]


class SubidaThingSpeak:
    def __init__(self, api_key, url=URL, intervalo=INTERVALO_S, usar_ts_origen=USAR_TS_ORIGEN):
        self.api_key = api_key
        self.url = url
        self.intervalo = intervalo
        self.usar_ts_origen = usar_ts_origen
        self._ultimo = None          # muestra mas reciente aun sin subir
        self._seq_subido = -1
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def ofrecer(self, d):
        """Llamado por el suscriptor con cada trama nueva (no bloquea)."""
        with self._lock:
            if self._ultimo is None or d["seq"] > self._ultimo["seq"]:
                self._ultimo = d

    def armar_datos(self, d):
        datos = {"api_key": self.api_key}
        for campo, clave in CAMPOS:
            if d.get(clave) is not None:
                datos[campo] = d[clave]
        if self.usar_ts_origen:   # hora del muestreo (epoch UTC), no la de llegada
            datos["created_at"] = datetime.fromtimestamp(d["ts"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return datos

    def subir_pendiente(self):
        """True si subio una muestra. Si falla, la deja pendiente para el siguiente ciclo."""
        with self._lock:
            d = self._ultimo
        if d is None or d["seq"] <= self._seq_subido:
            return False
        cuerpo = urllib.parse.urlencode(self.armar_datos(d)).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url, data=cuerpo), timeout=5) as r:
                respuesta = r.read().decode().strip()
        except (urllib.error.URLError, OSError) as e:
            log.warning("ThingSpeak no disponible (%s); se reintenta", e)
            return False
        if respuesta in ("", "0"):    # 200 con "0" = ThingSpeak no guardo el dato
            log.warning("ThingSpeak rechazo el dato (seq=%s); se reintenta", d["seq"])
            return False
        self._seq_subido = d["seq"]
        log.info("ThingSpeak: subido seq=%s (entrada %s)", d["seq"], respuesta)
        return True

    def _bucle(self):
        while not self._stop.wait(self.intervalo):
            try:
                self.subir_pendiente()
            except Exception:
                log.exception("error inesperado en la subida a ThingSpeak")

    def iniciar(self):
        threading.Thread(target=self._bucle, name="thingspeak", daemon=True).start()
        log.info("subida a ThingSpeak activa (cada %d s)", self.intervalo)

    def detener(self):
        self._stop.set()


def desde_entorno():
    clave = os.environ.get("THINGSPEAK_API_KEY", "").strip()
    return SubidaThingSpeak(clave) if clave else None
