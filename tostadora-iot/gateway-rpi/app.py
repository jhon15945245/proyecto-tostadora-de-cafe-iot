#!/usr/bin/env python3
"""Pagina web de la tostadora: solo LEE de SQLite (el guardado lo hace subscriber.py)."""
import csv
import io
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, Response, abort, jsonify, render_template_string, request

BASE = Path(__file__).resolve().parent
DB_PATH = os.environ.get("DB_PATH", str(BASE / "tostadora.db"))
OLED_ENABLED = os.environ.get("OLED", "0") == "1"
OLED_ADDR = int(os.environ.get("OLED_ADDR", "0x3C"), 16)
INTERVALO = 5
OFFLINE_TRAS_S = 60

ESTADOS = {0: "REPOSO", 1: "PRECALENTAMIENTO", 2: "CARGA", 3: "TUESTE", 4: "MANUAL",
           5: "ENFRIAMIENTO", 6: "TERMINADO", 7: "FALLA"}

app = Flask(__name__)


def bd():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript((BASE / "schema.sql").read_text(encoding="utf-8"))
    return conn


def fmt_ts(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if ts else "-"


def parse_ts(valor, defecto):
    """Acepta epoch (entero) o ISO 8601 (se interpreta en UTC si no trae zona)."""
    if valor is None or valor == "":
        return defecto
    try:
        return int(valor)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(valor)
    except ValueError:
        abort(400, "fecha invalida: usa epoch o ISO 8601, p. ej. 2026-12-03T10:00:00")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


# ---------- Consultas preparadas (E4) ----------

SQL_ULTIMAS = """SELECT device_id, seq, ts_origen, ts_recepcion, temp_c, setpoint_c, heat_pct,
                        estado, prox, fan_rpm, perfil
                 FROM lecturas ORDER BY id DESC LIMIT ?"""

SQL_ULTIMO_POR_NODO = """SELECT l.* FROM lecturas l
                         JOIN (SELECT device_id, MAX(seq) AS m FROM lecturas GROUP BY device_id) x
                           ON l.device_id = x.device_id AND l.seq = x.m"""

SQL_RANGO = """SELECT device_id, seq, ts_origen, ts_recepcion, t_s, temp_c, setpoint_c, heat_pct,
                      estado, prox, fan_rpm, perfil
               FROM lecturas
               WHERE device_id = ? AND ts_origen BETWEEN ? AND ?
               ORDER BY ts_origen, seq LIMIT 20000"""

SQL_POR_HORA = """SELECT strftime('%Y-%m-%d %H:00', ts_origen, 'unixepoch') AS hora,
                         COUNT(*) AS n, ROUND(AVG(temp_c), 2) AS temp_prom,
                         MIN(temp_c) AS temp_min, MAX(temp_c) AS temp_max
                  FROM lecturas WHERE device_id = ?
                  GROUP BY hora ORDER BY hora DESC LIMIT 48"""

SQL_DESFASE = "SELECT AVG(ts_recepcion - ts_origen) FROM lecturas WHERE ts_origen > ?"


# ---------- Rutas ----------

HTML = """
<!DOCTYPE html>
<html lang="es"><head>
<meta charset="UTF-8"><meta http-equiv="refresh" content="5">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tostadora IoT</title>
<style>
 body{font-family:Arial,sans-serif;background:#f0f3f8;color:#222;text-align:center;padding:20px}
 h1{color:#0056b3} table{width:97%;max-width:1100px;margin:10px auto;border-collapse:collapse;background:#fff}
 th,td{border:1px solid #ddd;padding:8px} th{background:#0056b3;color:#fff} tr:nth-child(even){background:#f3f6fa}
 .on{color:#0a7d2c;font-weight:bold} .off{color:#b00020;font-weight:bold} .tabla{overflow-x:auto}
</style></head><body>
<h1>Tostadora IoT</h1>
<p>Raspberry Pi | Mosquitto | SQLite | Flask</p>
<h3>Estado de los nodos</h3>
<div class="tabla"><table>
<tr><th>Nodo</th><th>Estado</th><th>Ultimo mensaje (UTC)</th></tr>
{% for n in nodos %}
<tr><td>{{ n.device_id }}</td>
<td class="{{ 'on' if n.estado_visible == 'online' else 'off' }}">{{ n.estado_visible }}</td>
<td>{{ n.last_seen_txt }}</td></tr>
{% else %}<tr><td colspan="3">Sin nodos todavia</td></tr>{% endfor %}
</table></div>
<p>Total de lecturas: <b>{{ total }}</b> | Desfase medio ESP32 a Raspberry (ultima hora): <b>{{ desfase }}</b></p>
<h3>Ultimas 15 lecturas</h3>
<div class="tabla"><table>
<tr><th>Fecha UTC (origen)</th><th>Nodo</th><th>seq</th><th>Temp</th><th>Consigna</th><th>Calor</th>
<th>Estado</th><th>Prox.</th><th>Ventilador</th><th>Perfil</th></tr>
{% for d in datos %}
<tr><td>{{ d.fecha }}</td><td>{{ d.device_id }}</td><td>{{ d.seq }}</td>
<td>{{ "%.1f"|format(d.temp_c) }} C</td>
<td>{{ "%.1f"|format(d.setpoint_c) ~ " C" if d.setpoint_c is not none else "N/D" }}</td>
<td>{{ d.heat_pct ~ " %" if d.heat_pct is not none else "N/D" }}</td>
<td>{{ d.estado_txt }}</td><td>{{ "SI" if d.prox else "no" }}</td>
<td>{{ d.fan_rpm ~ " rpm" if d.fan_rpm is not none else "N/D" }}</td><td>{{ d.perfil or "N/D" }}</td></tr>
{% else %}<tr><td colspan="10">Sin lecturas disponibles</td></tr>{% endfor %}
</table></div>
<p>Actualizacion automatica cada 5 segundos |
<a href="/api/ultimo">ultimo por nodo</a> | <a href="/api/por_hora?device_id={{ nodo_ejemplo }}">promedios por hora</a></p>
</body></html>
"""


@app.route("/")
def dashboard():
    ahora = int(time.time())
    with bd() as conn:
        filas = conn.execute(SQL_ULTIMAS, (15,)).fetchall()
        nodos = conn.execute("SELECT device_id, estado, last_seen FROM nodos ORDER BY device_id").fetchall()
        total = conn.execute("SELECT COUNT(*) FROM lecturas").fetchone()[0]
        desf = conn.execute(SQL_DESFASE, (ahora - 3600,)).fetchone()[0]
    datos = [dict(f, fecha=fmt_ts(f["ts_origen"]), estado_txt=ESTADOS.get(f["estado"], "N/D")) for f in filas]
    nodos_v = []
    for n in nodos:
        visible = n["estado"]
        if visible == "online" and ahora - n["last_seen"] > OFFLINE_TRAS_S:
            visible = "sin datos recientes"
        nodos_v.append({"device_id": n["device_id"], "estado_visible": visible,
                        "last_seen_txt": fmt_ts(n["last_seen"])})
    return render_template_string(
        HTML, datos=datos, nodos=nodos_v, total=total,
        desfase="N/D" if desf is None else f"{desf:.1f} s",
        nodo_ejemplo=nodos[0]["device_id"] if nodos else "")


@app.route("/api/ultimo")
def api_ultimo():
    with bd() as conn:
        return jsonify([dict(r) for r in conn.execute(SQL_ULTIMO_POR_NODO)])


@app.route("/api/rango")
def api_rango():
    device = request.args.get("device_id") or abort(400, "falta device_id")
    desde = parse_ts(request.args.get("desde"), 0)
    hasta = parse_ts(request.args.get("hasta"), int(time.time()) + 86400)
    with bd() as conn:
        return jsonify([dict(r) for r in conn.execute(SQL_RANGO, (device, desde, hasta))])


@app.route("/api/por_hora")
def api_por_hora():
    device = request.args.get("device_id") or abort(400, "falta device_id")
    with bd() as conn:
        return jsonify([dict(r) for r in conn.execute(SQL_POR_HORA, (device,))])


@app.route("/exportar.csv")
def exportar_csv():
    device = request.args.get("device_id") or abort(400, "falta device_id")
    desde = parse_ts(request.args.get("desde"), 0)
    hasta = parse_ts(request.args.get("hasta"), int(time.time()) + 86400)
    with bd() as conn:
        filas = conn.execute(SQL_RANGO, (device, desde, hasta)).fetchall()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(filas[0].keys() if filas else ["sin_datos"])
    for f in filas:
        w.writerow(list(f))
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={device}.csv"})


# ---------- OLED de la Raspberry (opcional, OLED=1) ----------

def actualizar_oled():
    try:
        from luma.core.interface.serial import i2c
        from luma.core.render import canvas
        from luma.oled.device import sh1106
        oled = sh1106(i2c(port=1, address=OLED_ADDR), width=128, height=64)
    except Exception as e:
        print(f"OLED no disponible ({e}); la web sigue funcionando.", flush=True)
        return
    while True:
        try:
            with bd() as conn:
                d = conn.execute(SQL_ULTIMAS, (1,)).fetchone()
            with canvas(oled) as draw:
                draw.text((0, 0), "TOSTADORA IoT", fill="white")
                draw.line((0, 12, 127, 12), fill="white")
                if d:
                    draw.text((0, 20), f"Temp: {d['temp_c']:.1f} C", fill="white")
                    draw.text((0, 34), f"Estado: {ESTADOS.get(d['estado'], 'N/D')}", fill="white")
                    draw.text((0, 48), f"seq: {d['seq']}", fill="white")
                else:
                    draw.text((0, 30), "Sin datos", fill="white")
        except Exception as e:
            print(f"ERROR OLED: {e}", flush=True)
        time.sleep(INTERVALO)


if __name__ == "__main__":
    bd().close()
    if OLED_ENABLED:
        threading.Thread(target=actualizar_oled, daemon=True).start()
    app.run(host="0.0.0.0", port=5000, debug=False, use_reloader=False)

