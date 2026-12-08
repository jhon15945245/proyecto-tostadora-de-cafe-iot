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
        self.assertIn(b"tostadora-01", cli.get("/").data)
        self.assertEqual(len(cli.get("/api/ultimo").json), 1)
        self.assertEqual(cli.get("/api/ultimo").json[0]["seq"], 3)
        self.assertEqual(len(cli.get("/api/rango?device_id=tostadora-01").json), 3)
        self.assertEqual(cli.get("/api/rango?device_id=tostadora-01&desde=foo").status_code, 400)
        self.assertEqual(cli.get("/api/por_hora?device_id=tostadora-01").json[0]["n"], 3)
        csv_txt = cli.get("/exportar.csv?device_id=tostadora-01").data.decode()
        self.assertEqual(len(csv_txt.strip().splitlines()), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
