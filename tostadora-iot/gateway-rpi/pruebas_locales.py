#!/usr/bin/env python3
"""Pruebas sin broker ni ESP32:  python3 pruebas_locales.py"""
import json
import os
import tempfile
import time
import unittest

_tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(_tmp, "prueba.db")

import app as web          # noqa: E402
import subscriber as sub   # noqa: E402


def trama(seq=1, **extra):
    d = {"v": 1, "device_id": "tostadora-01", "seq": seq, "ts": int(time.time()), "t_s": seq,
         "temp_c": 150.5, "setpoint_c": 200.0, "heat_pct": 50, "estado": 3, "prox": 0,
         "fan_rpm": 3000, "perfil": "MEDIO"}
    d.update(extra)
    return json.dumps(d).encode()


class Gateway(unittest.TestCase):
    def setUp(self):
        if os.path.exists(os.environ["DB_PATH"]):
            os.remove(os.environ["DB_PATH"])
        self.conn = sub.abrir_bd(os.environ["DB_PATH"])

    def filas(self):
        return self.conn.execute("SELECT COUNT(*) FROM lecturas").fetchone()[0]

    def test_valida_se_guarda(self):
        sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/datos", trama(1))
        self.assertEqual(self.filas(), 1)

    def test_duplicado_no_repite_fila(self):
        for _ in range(3):
            sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/datos", trama(7))
        self.assertEqual(self.filas(), 1)

    def test_malformadas_no_tumban_ni_se_guardan(self):
        malas = [b"{no json", b"[1,2]", b"\xff\xfe", trama(2, temp_c="caliente"), trama(seq=-1),
                 trama(4, v=2), trama(5, heat_pct=500), trama(6, device_id="ajeno"),
                 json.dumps({"v": 1, "device_id": "tostadora-01", "seq": 9, "ts": 1}).encode()]
        for m in malas:
            sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/datos", m)
        self.assertEqual(self.filas(), 0)

    def test_bool_no_cuenta_como_entero(self):
        sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/datos", trama(seq=True))
        self.assertEqual(self.filas(), 0)

    def test_lwt_offline_online(self):
        sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/estado", b"offline")
        est = self.conn.execute("SELECT estado FROM nodos WHERE device_id='tostadora-01'").fetchone()[0]
        self.assertEqual(est, "offline")
        sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/datos", trama(1))
        est = self.conn.execute("SELECT estado FROM nodos WHERE device_id='tostadora-01'").fetchone()[0]
        self.assertEqual(est, "online")

    def test_desfase(self):
        d = sub.validar(trama(1), "tostadora-01")
        sub.guardar(self.conn, d, ahora=d["ts"] + 2)
        avg = self.conn.execute("SELECT AVG(ts_recepcion - ts_origen) FROM lecturas").fetchone()[0]
        self.assertEqual(avg, 2)

    def test_wal_activo(self):
        self.assertEqual(self.conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")

    def test_web(self):
        for s in (1, 2, 3):
            sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/datos", trama(s))
        cli = web.app.test_client()
        self.assertEqual(cli.get("/").status_code, 200)
        self.assertIn(b"/api/datos", cli.get("/").data)
        self.assertEqual(len(cli.get("/api/ultimo").json), 1)
        self.assertEqual(cli.get("/api/ultimo").json[0]["seq"], 3)
        self.assertEqual(len(cli.get("/api/rango?device_id=tostadora-01").json), 3)
        self.assertEqual(cli.get("/api/rango?device_id=tostadora-01&desde=foo").status_code, 400)
        self.assertEqual(cli.get("/api/por_hora?device_id=tostadora-01").json[0]["n"], 3)
        csv_txt = cli.get("/exportar.csv?device_id=tostadora-01").data.decode()
        self.assertEqual(len(csv_txt.strip().splitlines()), 4)

    # ---------- W1: API /api/datos ----------
    def test_api_datos_incremental(self):
        for s in range(1, 6):
            sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/datos", trama(s))
        cli = web.app.test_client()
        r = cli.get("/api/datos").json                       # carga inicial: lo mas reciente, en orden
        self.assertTrue(r["ok"])
        self.assertEqual([i["seq"] for i in r["items"]], [1, 2, 3, 4, 5])
        self.assertEqual((r["total"], r["pendientes"], r["ultimo_id"]), (5, 5, 5))
        r = cli.get("/api/datos?desde_id=3").json            # solo lo nuevo
        self.assertEqual([i["seq"] for i in r["items"]], [4, 5])
        self.assertEqual(cli.get("/api/datos?desde_id=5").json["items"], [])
        self.assertEqual(len(cli.get("/api/datos?limit=2").json["items"]), 2)
        self.assertEqual(cli.get("/api/datos?desde_id=abc").status_code, 400)

    def test_api_datos_base_vacia(self):
        r = web.app.test_client().get("/api/datos")
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json["items"], r.json["total"], r.json["pendientes"]), ([], 0, 0))

    def test_api_datos_base_ausente_no_se_cae(self):
        ruta = web.DB_PATH
        web.DB_PATH = os.path.join(_tmp, "no_existe", "x.db")
        try:
            cli = web.app.test_client()
            r = cli.get("/api/datos")
            self.assertEqual((r.status_code, r.json["error"]), (503, "base_no_disponible"))
            self.assertEqual(cli.get("/").status_code, 200)   # la pagina sigue cargando
        finally:
            web.DB_PATH = ruta

    def test_conexion_web_es_de_solo_lectura(self):
        import sqlite3
        ro = web.bd()
        with self.assertRaises(sqlite3.OperationalError):
            ro.execute("DELETE FROM lecturas")

    # ---------- P1: cola persistente (migracion) ----------
    def test_columna_ts_enviado_y_migracion(self):
        import sqlite3
        ruta = os.path.join(_tmp, "vieja.db")
        if os.path.exists(ruta):
            os.remove(ruta)
        viejo = sqlite3.connect(ruta)
        viejo.executescript("""CREATE TABLE lecturas (id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT NOT NULL,
            seq INTEGER NOT NULL, ts_origen INTEGER NOT NULL, ts_recepcion INTEGER NOT NULL, t_s INTEGER,
            temp_c REAL NOT NULL, setpoint_c REAL, heat_pct INTEGER, estado INTEGER, prox INTEGER, fan_rpm INTEGER,
            perfil TEXT, UNIQUE (device_id, seq));
            INSERT INTO lecturas (device_id, seq, ts_origen, ts_recepcion, temp_c) VALUES ('d', 1, 100, 100, 20.0);""")
        viejo.commit(); viejo.close()
        nueva = sub.abrir_bd(ruta)                           # migra sin perder datos
        self.assertEqual(nueva.execute("SELECT seq, ts_enviado FROM lecturas").fetchall(), [(1, 0)])  # historial: omitido
        sub.abrir_bd(ruta).close()                           # idempotente
        nueva.execute("INSERT INTO lecturas (device_id, seq, ts_origen, ts_recepcion, temp_c) VALUES ('d', 2, 101, 101, 21.0)")
        self.assertIsNone(nueva.execute("SELECT ts_enviado FROM lecturas WHERE seq = 2").fetchone()[0])  # nueva: pendiente

    def test_lecturas_nuevas_quedan_pendientes(self):
        sub.procesar_mensaje(self.conn, "tostadora/tostadora-01/datos", trama(1))
        self.assertIsNone(self.conn.execute("SELECT ts_enviado FROM lecturas").fetchone()[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
