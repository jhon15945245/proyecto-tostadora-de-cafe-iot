#!/usr/bin/env python3
"""Compara SQLite con el canal de ThingSpeak (evidencia de I1 y T3).

Uso (en la Raspberry, con Internet):
  python3 verificar_thingspeak.py --desde "2026-12-08 15:00:00" --hasta "2026-12-08 16:00:00"
Las fechas son UTC (o epoch). Variables: THINGSPEAK_CHANNEL_ID, THINGSPEAK_READ_KEY (solo si el canal es privado), DB_PATH.
Muestra: conteo en SQLite (publicadas / pendientes) vs conteo de feeds del canal, y compara N registros al azar.
"""
import argparse
import json
import os
import random
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

DB_PATH = os.environ.get("DB_PATH", "/opt/tostadora-gateway/tostadora.db")
CANAL = os.environ.get("THINGSPEAK_CHANNEL_ID", "")
LECTURA = os.environ.get("THINGSPEAK_READ_KEY", "")
URL = os.environ.get("THINGSPEAK_URL", "https://api.thingspeak.com").rstrip("/")


def a_epoch(txt):
    try:
        return int(txt)
    except ValueError:
        return int(datetime.fromisoformat(txt).replace(tzinfo=timezone.utc).timestamp())


def utc_txt(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def feeds(desde, hasta):
    q = {"start": utc_txt(desde), "end": utc_txt(hasta), "results": 8000, "timezone": "UTC"}
    if LECTURA:
        q["api_key"] = LECTURA
    with urllib.request.urlopen(f"{URL}/channels/{CANAL}/feeds.json?" + urllib.parse.urlencode(q), timeout=30) as r:
        return json.load(r).get("feeds", [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desde", default=str(int(time.time()) - 3600))
    ap.add_argument("--hasta", default=str(int(time.time()) + 60))
    ap.add_argument("--muestras", type=int, default=5)
    a = ap.parse_args()
    if not CANAL:
        sys.exit("Falta THINGSPEAK_CHANNEL_ID en el entorno (source /etc/tostadora-gateway.env).")
    desde, hasta = a_epoch(a.desde), a_epoch(a.hasta)

    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    total, pub, pend = db.execute(
        "SELECT COUNT(*), SUM(ts_enviado > 0), SUM(ts_enviado IS NULL) FROM lecturas WHERE ts_origen BETWEEN ? AND ?",
        (desde, hasta)).fetchone()
    fe = feeds(desde, hasta)
    print(f"Ventana UTC: {utc_txt(desde)}  ->  {utc_txt(hasta)}")
    print(f"SQLite     : {total} registros ({pub or 0} publicados, {pend or 0} pendientes)")
    print(f"ThingSpeak : {len(fe)} registros")
    if len(fe) >= 8000:
        print("AVISO: ThingSpeak devuelve como maximo 8000 por consulta; acorta la ventana.")
    print("RESULTADO  :", "COINCIDEN" if (pub or 0) == len(fe) else f"DIFERENCIA de {abs((pub or 0) - len(fe))}")

    por_ts = {}
    for f in fe:
        por_ts[int(datetime.strptime(f["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())] = f
    filas = db.execute("SELECT seq, ts_origen, temp_c, setpoint_c, heat_pct FROM lecturas "
                       "WHERE ts_enviado > 0 AND ts_origen BETWEEN ? AND ?", (desde, hasta)).fetchall()
    print(f"\nComparacion de {min(a.muestras, len(filas))} registros al azar (T3):")
    print(f"{'seq':>8} {'hora UTC (origen)':<20} {'SQLite temp':>12} {'ThingSpeak':>12}  estado")
    for seq, ts, temp, _, _ in random.sample(filas, min(a.muestras, len(filas))):
        f = por_ts.get(ts)
        val = float(f["field1"]) if f and f.get("field1") not in (None, "") else None
        ok = val is not None and abs(val - temp) < 0.01
        print(f"{seq:>8} {utc_txt(ts):<20} {temp:>12.2f} {('-' if val is None else format(val, '.2f')):>12}  {'OK' if ok else 'NO COINCIDE'}")


if __name__ == "__main__":
    main()
