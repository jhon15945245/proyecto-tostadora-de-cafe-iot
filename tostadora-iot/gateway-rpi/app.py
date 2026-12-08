#!/usr/bin/env python3
"""Pagina web de la tostadora: solo LEE de SQLite (conexion mode=ro; el guardado lo hace subscriber.py).

La pagina se actualiza cada 5 s con fetch() a /api/datos?desde_id=N (solo pide registros nuevos),
dibuja la grafica en un canvas (sin librerias externas: funciona sin Internet) y avisa si el servidor
o la base dejan de responder.
"""
import csv
import io
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request

import gwdb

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
    """Conexion de solo lectura: la pagina nunca escribe ni bloquea al suscriptor (WAL)."""
    return gwdb.abrir_lectura(DB_PATH)


@app.errorhandler(sqlite3.Error)
def base_no_disponible(e):
    """Base ausente, bloqueada o danada: se responde 503 y el servidor sigue vivo."""
    return jsonify(ok=False, error="base_no_disponible"), 503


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


# ---------- Pagina (W2, W3) ----------

HTML = r"""<!DOCTYPE html>
<html lang="es"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tostadora IoT - monitor</title>
<style>
:root{--bg:#f3f4f6;--panel:#fff;--ink:#1b2330;--muted:#5b6675;--line:#d8dde4;--ok:#16793a;--bad:#b3261e;--warn:#935f00;
--temp:#c2410c;--set:#475569;--heat:#2563eb;--head:#1f2937}
@media (prefers-color-scheme:dark){:root{--bg:#11151b;--panel:#1a2029;--ink:#e5e9ef;--muted:#98a4b3;--line:#2b3440;
--ok:#4ade80;--bad:#f87171;--warn:#fbbf24;--temp:#fb923c;--set:#94a3b8;--heat:#60a5fa;--head:#0b0e13}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{background:var(--head);color:#fff;padding:14px 20px;display:flex;flex-wrap:wrap;gap:10px 24px;align-items:center;justify-content:space-between}
header h1{margin:0;font-size:1.2rem;font-weight:650;letter-spacing:.01em}
header small{color:#aab4c2;display:block;font-weight:400}
.estado{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.badge{padding:4px 12px;border-radius:999px;font-weight:600;font-size:.9rem;border:1px solid transparent}
.badge.ok{background:#e4f5ea;color:#11602d}.badge.bad{background:#fde8e6;color:#8f1d16}.badge.warn{background:#fff1d6;color:#7a4e00}
main{max-width:1180px;margin:0 auto;padding:16px}
.tarjetas{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-bottom:14px}
.tarjeta{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 14px}
.tarjeta span{display:block;color:var(--muted);font-size:.8rem}
.tarjeta b{font-size:1.35rem;font-variant-numeric:tabular-nums}
.tarjeta em{display:block;font-style:normal;color:var(--muted);font-size:.82rem}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin-bottom:14px}
.panel h2{margin:0 0 8px;font-size:1rem}
.leyenda{display:flex;gap:16px;flex-wrap:wrap;color:var(--muted);font-size:.85rem;margin-bottom:6px}
.leyenda i{display:inline-block;width:18px;height:0;border-top:3px solid;vertical-align:middle;margin-right:5px}
canvas{width:100%;height:280px;display:block}
.tabla{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-weight:600;font-size:.82rem;position:sticky;top:0;background:var(--panel)}
.nota{color:var(--muted);font-size:.85rem}
</style></head><body>
<header>
 <h1>Tostadora IoT<small>Raspberry Pi &middot; Mosquitto &middot; SQLite</small></h1>
 <div class="estado"><span id="conexion" class="badge warn">Conectando...</span>
 <span>Ultima actualizacion: <b id="actualizado">-</b></span></div>
</header>
<main>
 <div class="tarjetas">
  <div class="tarjeta"><span>Nodo</span><b id="nodo">-</b><em id="nodo_est"></em></div>
  <div class="tarjeta"><span>Temperatura</span><b id="t_actual">-</b><em id="t_estado"></em></div>
  <div class="tarjeta"><span>Registros guardados</span><b id="total">-</b><em>en SQLite</em></div>
  <div class="tarjeta"><span>Pendientes de publicar</span><b id="pend">-</b><em id="sync"></em></div>
 </div>
 <div class="panel"><h2>Grafica de las variables</h2>
  <div class="leyenda"><span><i style="border-color:var(--temp)"></i>Temperatura (&deg;C)</span>
  <span><i style="border-color:var(--set);border-top-style:dashed"></i>Objetivo (&deg;C)</span>
  <span><i style="border-color:var(--heat)"></i>Calor (%, eje derecho)</span></div>
  <canvas id="grafica"></canvas></div>
 <div class="panel"><h2>Ultimas lecturas <span class="nota" id="nota_filas"></span></h2>
  <div class="tabla"><table><thead><tr><th>Fecha y hora</th><th>seq</th><th>Temp (&deg;C)</th><th>Objetivo (&deg;C)</th>
  <th>Calor (%)</th><th>Estado</th><th>Prox.</th><th>Ventilador (rpm)</th><th>Perfil</th></tr></thead>
  <tbody id="filas"><tr><td colspan="9">Cargando...</td></tr></tbody></table></div></div>
 <p class="nota">Se actualiza cada 5 s sin recargar la pagina &middot; <a href="/api/ultimo">ultimo por nodo</a> &middot;
 <a href="/api/datos">/api/datos</a></p>
</main>
<script>
const INTERVALO_MS = 5000, MAX_TABLA = 50, MAX_PUNTOS = 300, TIMEOUT_MS = 4000;
const ESTADOS = {0:"Reposo",1:"Precalentamiento",2:"Carga",3:"Tueste",4:"Manual",5:"Enfriamiento",6:"Terminado",7:"Falla"};
const SYNC = {sin_configurar:"ThingSpeak sin configurar", al_dia:"ThingSpeak al dia", publicando:"publicando a ThingSpeak",
  reintentando:"ThingSpeak: reintentando", limite:"ThingSpeak: limite de tasa", clave_invalida:"ThingSpeak: clave invalida"};
let filas = [], ultimoId = 0, enCurso = false;
const $ = id => document.getElementById(id);
const fecha = ts => new Date(ts * 1000).toLocaleString("es-CO", {year:"numeric", month:"2-digit", day:"2-digit",
  hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false});
const num = (v, d) => (v === null || v === undefined) ? "-" : Number(v).toFixed(d);

function conexion(clase, texto){ const b = $("conexion"); b.className = "badge " + clase; b.textContent = texto; }

async function actualizar(){
  if (enCurso) return;
  enCurso = true;
  const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const url = ultimoId > 0 ? "/api/datos?desde_id=" + ultimoId : "/api/datos?limit=" + MAX_PUNTOS;
    const r = await fetch(url, {signal: ctl.signal, cache: "no-store"});
    const d = await r.json();
    if (!r.ok || !d.ok) { conexion("warn", "Base de datos no disponible"); return; }
    if (d.ultimo_id < ultimoId) { ultimoId = 0; filas = []; }           // la base se reinicio: volver a empezar
    filas = filas.concat(d.items).slice(-MAX_PUNTOS);
    if (d.items.length) ultimoId = d.items[d.items.length - 1].id;
    pintarTarjetas(d); pintarTabla(); dibujar();
    conexion("ok", "En linea");
    $("actualizado").textContent = new Date().toLocaleTimeString("es-CO", {hour12:false});
  } catch (e) {
    conexion("bad", "Sin conexion con el servidor");                    // se recupera sola en el siguiente ciclo
  } finally { clearTimeout(t); enCurso = false; }
}

function pintarTarjetas(d){
  const u = filas[filas.length - 1], n = d.nodos[0];
  $("total").textContent = d.total;
  $("pend").textContent = d.pendientes;
  $("pend").style.color = d.pendientes > 0 ? "var(--warn)" : "";
  $("sync").textContent = SYNC[d.sync.estado] || d.sync.estado || "";
  if (n) { $("nodo").textContent = n.device_id; $("nodo_est").textContent = n.estado_visible; }
  if (u) { $("t_actual").textContent = num(u.temp_c, 1) + " \u00b0C"; $("t_estado").textContent = ESTADOS[u.estado] || ""; }
}

function pintarTabla(){
  const vista = filas.slice(-MAX_TABLA).reverse();
  $("nota_filas").textContent = "(ultimas " + vista.length + ")";
  $("filas").innerHTML = vista.length ? vista.map(f => "<tr><td>" + fecha(f.ts_origen) + "</td><td>" + f.seq + "</td><td>" +
    num(f.temp_c, 1) + "</td><td>" + num(f.setpoint_c, 1) + "</td><td>" + num(f.heat_pct, 0) + "</td><td>" +
    (ESTADOS[f.estado] || "-") + "</td><td>" + (f.prox ? "SI" : "no") + "</td><td>" + num(f.fan_rpm, 0) + "</td><td>" +
    (f.perfil || "-") + "</td></tr>").join("") : '<tr><td colspan="9">Sin lecturas todavia</td></tr>';
}

function dibujar(){
  const c = $("grafica"), dpr = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
  const g = c.getContext("2d"), css = getComputedStyle(document.documentElement), col = n => css.getPropertyValue(n).trim();
  g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
  g.font = "12px system-ui, sans-serif"; g.fillStyle = col("--muted"); g.textBaseline = "middle";
  const datos = filas;
  if (datos.length < 2) { g.textAlign = "center"; g.fillText("Esperando datos...", w / 2, h / 2); return; }
  const m = {l:48, r:40, t:10, b:24}, pw = w - m.l - m.r, ph = h - m.t - m.b;
  const x0 = datos[0].ts_origen, x1 = Math.max(datos[datos.length - 1].ts_origen, x0 + 1);
  const ys = []; datos.forEach(f => { ys.push(f.temp_c); if (f.setpoint_c !== null) ys.push(f.setpoint_c); });
  let y0 = Math.min(...ys), y1 = Math.max(...ys); if (y1 - y0 < 5) { y0 -= 2.5; y1 += 2.5; }
  const X = t => m.l + (t - x0) / (x1 - x0) * pw, Y = v => m.t + ph - (v - y0) / (y1 - y0) * ph, YH = v => m.t + ph - v / 100 * ph;
  g.strokeStyle = col("--line"); g.lineWidth = 1; g.textAlign = "right";
  for (let i = 0; i <= 4; i++) {
    const y = m.t + ph * i / 4; g.beginPath(); g.moveTo(m.l, y); g.lineTo(w - m.r, y); g.stroke();
    g.fillStyle = col("--muted"); g.textAlign = "right"; g.fillText((y1 - (y1 - y0) * i / 4).toFixed(0), m.l - 6, y);
    g.textAlign = "left"; g.fillText((100 - 25 * i) + "%", w - m.r + 6, y);
  }
  g.textAlign = "center";
  for (let i = 0; i <= 3; i++) { const t = x0 + (x1 - x0) * i / 3;
    g.fillText(new Date(t * 1000).toLocaleTimeString("es-CO", {hour12:false}), X(t), h - 8); }
  const linea = (campo, color, ancho, f, guion) => {
    g.beginPath(); g.strokeStyle = color; g.lineWidth = ancho; g.setLineDash(guion || []); let abierto = false;
    datos.forEach(d => { if (d[campo] === null) { abierto = false; return; }
      const x = X(d.ts_origen), y = f(d[campo]); if (abierto) g.lineTo(x, y); else { g.moveTo(x, y); abierto = true; } });
    g.stroke(); g.setLineDash([]);
  };
  linea("heat_pct", col("--heat"), 1, YH); linea("setpoint_c", col("--set"), 1.5, Y, [6, 4]); linea("temp_c", col("--temp"), 2.2, Y);
}

window.addEventListener("resize", dibujar);
actualizar(); setInterval(actualizar, INTERVALO_MS);
</script></body></html>
"""


@app.route("/")
def dashboard():
    # La pagina es estatica: no toca la base, asi que siempre carga; los datos llegan por /api/datos.
    return Response(HTML, mimetype="text/html")


def _entero(valor, defecto, minimo, maximo):
    if valor is None or valor == "":
        return defecto
    try:
        n = int(valor)
    except ValueError:
        abort(400, "parametro entero invalido")
    return max(minimo, min(maximo, n))


SQL_NUEVOS = """SELECT id, device_id, seq, ts_origen, ts_recepcion, temp_c, setpoint_c, heat_pct, estado,
                       prox, fan_rpm, perfil FROM lecturas WHERE id > ? ORDER BY id LIMIT ?"""
SQL_INICIAL = """SELECT * FROM (SELECT id, device_id, seq, ts_origen, ts_recepcion, temp_c, setpoint_c, heat_pct,
                       estado, prox, fan_rpm, perfil FROM lecturas ORDER BY id DESC LIMIT ?) ORDER BY id"""


@app.route("/api/datos")
def api_datos():
    """Registros nuevos desde un id (consultas parametrizadas) + estado de nodos y de la cola de ThingSpeak."""
    desde = request.args.get("desde_id")
    limite = _entero(request.args.get("limit"), 500, 1, 1000)
    ahora = int(time.time())
    with bd() as conn:
        if desde is None or desde == "":
            filas = conn.execute(SQL_INICIAL, (limite,)).fetchall()
        else:
            filas = conn.execute(SQL_NUEVOS, (_entero(desde, 0, 0, 2**62), limite)).fetchall()
        ultimo_id, total = conn.execute("SELECT COALESCE(MAX(id), 0), COUNT(*) FROM lecturas").fetchone()
        pendientes = conn.execute("SELECT COUNT(*) FROM lecturas WHERE ts_enviado IS NULL").fetchone()[0]
        nodos = conn.execute("SELECT device_id, estado, last_seen FROM nodos ORDER BY device_id").fetchall()
        sync = conn.execute("SELECT estado, detalle, ultimo_ok, actualizado FROM sync_estado WHERE id = 1").fetchone()
    nodos_v = []
    for n in nodos:
        visible = n["estado"]
        if visible == "online" and ahora - n["last_seen"] > OFFLINE_TRAS_S:
            visible = "sin datos recientes"
        nodos_v.append({"device_id": n["device_id"], "estado": n["estado"], "estado_visible": visible,
                        "last_seen": n["last_seen"]})
    return jsonify(ok=True, servidor_ts=ahora, items=[dict(f) for f in filas], ultimo_id=ultimo_id, total=total,
                   pendientes=pendientes, nodos=nodos_v,
                   sync=dict(sync) if sync else {"estado": "sin_configurar", "detalle": "", "ultimo_ok": None})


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
    gwdb.abrir_escritura(DB_PATH).close()   # crea/migra el esquema al arrancar; despues solo se lee
    if OLED_ENABLED:
        threading.Thread(target=actualizar_oled, daemon=True).start()
    app.run(host="0.0.0.0", port=5000, debug=False, use_reloader=False)
