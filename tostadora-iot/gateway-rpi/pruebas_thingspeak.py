#!/usr/bin/env python3
"""Pruebas del publicador a ThingSpeak SIN Internet (servidor HTTP falso):  python3 pruebas_thingspeak.py"""
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import gwdb
import thingspeak_worker as tw

_tmp = tempfile.mkdtemp()


class Falso(BaseHTTPRequestHandler):
    """Servidor que imita a ThingSpeak. Su comportamiento se cambia con Falso.modo."""
    modo, recibidos, retraso = ("202",), [], 0

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Falso.recibidos.append((self.path, cuerpo))
        if Falso.retraso:
            time.sleep(Falso.retraso)
        codigo, texto = {"202": (202, '{"success":true}'), "429": (429, ""), "401": (401, ""), "400": (400, ""),
                         "500": (500, ""), "cero": (200, "0")}[Falso.modo[0]]
        try:
            self.send_response(codigo)
            if codigo == 429:
                self.send_header("Retry-After", "120")
            self.end_headers()
            self.wfile.write(texto.encode())
        except OSError:   # el cliente ya se habia ido por timeout
            pass

    def log_message(self, *a):
        pass


class Publicacion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Falso)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.ruta = os.path.join(_tmp, f"t{time.time_ns()}.db")
        self.conn = gwdb.abrir_escritura(self.ruta)
        Falso.modo, Falso.recibidos, Falso.retraso = ("202",), [], 0
        self.reloj = [1_800_000_000]

    def filas(self, n, desde=1, ts0=1_796_700_000):
        self.conn.executemany(
            "INSERT INTO lecturas (device_id, seq, ts_origen, ts_recepcion, t_s, temp_c, setpoint_c, heat_pct, estado, prox, fan_rpm)"
            " VALUES ('tostadora-01', ?, ?, ?, ?, ?, 200.0, 50, 3, 0, 3000)",
            [(s, ts0 + s, ts0 + s + 1, s, 100 + s / 10) for s in range(desde, desde + n)])
        self.conn.commit()

    def pub(self, **kw):
        return tw.Publicador(self.conn, lambda lote: tw.publicar_lote(lote, "CLAVE", "123", self.url, timeout=2),
                             ahora=lambda: self.reloj[0], **kw)

    def estados(self):
        return dict(self.conn.execute("SELECT COALESCE(ts_enviado,'pend'), COUNT(*) FROM lecturas GROUP BY 1").fetchall())

    # P1 + T3: se marca solo tras el 202 y created_at es la hora de origen
    def test_marca_enviado_solo_tras_202_y_usa_ts_origen(self):
        self.filas(3)
        p = self.pub()
        self.assertEqual(p.paso(), 15)
        ruta, cuerpo = Falso.recibidos[0]
        self.assertEqual(ruta, "/channels/123/bulk_update.json")
        self.assertEqual(cuerpo["write_api_key"], "CLAVE")
        self.assertEqual([u["created_at"] for u in cuerpo["updates"]],
                         ["2026-12-08 03:20:01 +0000", "2026-12-08 03:20:02 +0000", "2026-12-08 03:20:03 +0000"])
        self.assertEqual(cuerpo["updates"][0]["field1"], 100.1)   # valor identico al de SQLite
        self.assertEqual(self.estados(), {1_800_000_000: 3})
        self.assertEqual(self.conn.execute("SELECT estado FROM sync_estado").fetchone()[0], "al_dia")

    def test_si_falla_el_envio_no_se_marca_nada(self):
        self.filas(5)
        p = tw.Publicador(self.conn, lambda lote: (_ for _ in ()).throw(RuntimeError("se cayo a mitad")))
        with self.assertRaises(RuntimeError):
            p.paso()
        self.assertEqual(self.estados(), {"pend": 5})

    # P2: lotes <= 960, orden, >= 15 s entre lotes, created_at original
    def test_lotes_de_960_en_orden(self):
        self.filas(2000)
        p, esperas = self.pub(), []
        while self.estados().get("pend"):
            esperas.append(p.paso())
        self.assertEqual([len(c["updates"]) for _, c in Falso.recibidos], [960, 960, 80])
        self.assertTrue(all(e >= 15 for e in esperas))
        ts = [u["created_at"] for _, c in Falso.recibidos for u in c["updates"]]
        self.assertEqual(ts, sorted(ts))
        self.assertEqual(len(set(ts)), 2000)                     # sin duplicados

    def test_sin_internet_reintenta_con_espera_creciente_y_luego_envia_todo(self):
        self.filas(30)
        p = tw.Publicador(self.conn, lambda lote: tw.publicar_lote(lote, "K", "1", "http://127.0.0.1:1", timeout=1),
                          ahora=lambda: self.reloj[0])
        self.assertEqual([p.paso() for _ in range(7)], [15, 30, 60, 120, 240, 300, 300])
        self.assertEqual(self.estados(), {"pend": 30})           # nada perdido ni marcado
        self.assertEqual(self.conn.execute("SELECT estado FROM sync_estado").fetchone()[0], "reintentando")
        p.publicar = lambda lote: tw.publicar_lote(lote, "K", "1", self.url, timeout=2)   # vuelve Internet
        self.assertEqual(p.paso(), 15)
        self.assertEqual(self.estados(), {1_800_000_000: 30})
        self.assertEqual(p.fallos, 0)

    def test_timeout_no_se_cae(self):
        self.filas(2)
        Falso.retraso = 3
        p = tw.Publicador(self.conn, lambda lote: tw.publicar_lote(lote, "K", "1", self.url, timeout=1))
        self.assertEqual(p.paso(), 15)
        self.assertEqual(self.estados(), {"pend": 2})

    def test_429_respeta_retry_after(self):
        self.filas(2)
        Falso.modo = ("429",)
        p = self.pub()
        self.assertEqual(p.paso(), 120)
        self.assertEqual(self.conn.execute("SELECT estado FROM sync_estado").fetchone()[0], "limite")
        self.assertEqual(self.estados(), {"pend": 2})

    def test_401_clave_invalida_no_marca_y_espera_mucho(self):
        self.filas(2)
        Falso.modo = ("401",)
        p = self.pub()
        self.assertEqual(p.paso(), 300)
        self.assertEqual(self.conn.execute("SELECT estado FROM sync_estado").fetchone()[0], "clave_invalida")
        self.assertEqual(self.estados(), {"pend": 2})

    def test_respuesta_cero_es_rechazo_y_500_es_reintento(self):
        self.filas(1)
        Falso.modo = ("cero",)
        self.assertEqual(tw.publicar_lote(self.pub().siguiente_lote(), "K", "1", self.url)[0], "rechazo")
        Falso.modo = ("500",)
        self.assertEqual(tw.publicar_lote(self.pub().siguiente_lote(), "K", "1", self.url)[0], "red")

    def test_400_aisla_el_registro_malo_y_sigue(self):
        self.filas(4)
        Falso.modo = ("400",)
        p, malos = self.pub(), []
        for _ in range(4):                                       # lote de 4 -> 2 -> 1 ; el 1 se descarta
            p.paso()
        self.assertEqual(self.estados().get(gwdb.RECHAZADO), 1)
        Falso.modo = ("202",)
        while self.estados().get("pend"):
            p.paso()
        self.assertEqual(self.estados(), {gwdb.RECHAZADO: 1, 1_800_000_000: 3})

    # P3: reanuda tras reiniciar sin reenviar lo confirmado ni depender de la hora de la Raspberry
    def test_reanuda_tras_reinicio_sin_duplicar(self):
        self.filas(10)
        p = self.pub(lote_max=4)
        p.paso()                                                 # 4 confirmados
        self.conn.close()                                        # "se apaga la Raspberry"
        self.conn = sqlite3.connect(self.ruta)                   # arranca otro proceso
        self.conn.execute("PRAGMA integrity_check")
        self.assertEqual(self.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.conn = gwdb.abrir_escritura(self.ruta)
        Falso.recibidos.clear()
        p2 = self.pub()
        p2.paso()
        enviados = [u["field1"] for _, c in Falso.recibidos for u in c["updates"]]
        self.assertEqual(len(enviados), 6)                       # solo los 6 pendientes
        self.assertEqual(self.estados(), {1_800_000_000: 10})

    def test_funciona_aunque_la_raspberry_no_tenga_hora(self):
        self.filas(2)
        self.reloj[0] = 0                                        # sin RTC ni NTP: time() ~ 0
        self.pub().paso()
        self.assertEqual(self.estados(), {1: 2})                 # marcado (>0), y created_at salio de ts_origen
        self.assertTrue(Falso.recibidos[0][1]["updates"][0]["created_at"].startswith("2026-12-08"))

    def test_historial_previo_no_se_publica(self):
        self.filas(3)
        self.conn.execute("UPDATE lecturas SET ts_enviado = 0")  # lo que hace la migracion
        self.conn.commit()
        self.assertEqual(self.pub().paso(), 15)
        self.assertEqual(Falso.recibidos, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
