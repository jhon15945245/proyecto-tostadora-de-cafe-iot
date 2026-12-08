"""Acceso comun a SQLite del gateway: esquema, migracion y conexion de solo lectura.

Estados de sincronizacion con ThingSpeak (columna lecturas.ts_enviado):
    NULL  pendiente de publicar
    > 0   publicado; guarda el epoch UTC de la confirmacion (HTTP 202)
    0     omitido: lectura anterior a la cola de publicacion, no se sube
    -1    rechazada por ThingSpeak incluso enviada sola (dato invalido); no se reintenta
"""
import sqlite3
import urllib.parse
from pathlib import Path

BASE = Path(__file__).resolve().parent
OMITIDO = 0
RECHAZADO = -1


def abrir_escritura(path):
    """Crea o migra el esquema y devuelve una conexion de escritura (WAL)."""
    conn = sqlite3.connect(path, timeout=10)
    conn.executescript((BASE / "schema.sql").read_text(encoding="utf-8"))
    columnas = {fila[1] for fila in conn.execute("PRAGMA table_info(lecturas)")}
    if "ts_enviado" not in columnas:
        try:
            conn.execute("ALTER TABLE lecturas ADD COLUMN ts_enviado INTEGER")
            # lo que ya existia antes de la cola es historial de pruebas: no se publica
            conn.execute("UPDATE lecturas SET ts_enviado = ?", (OMITIDO,))
            conn.commit()
        except sqlite3.OperationalError:
            conn.rollback()   # otro proceso hizo la migracion al mismo tiempo
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lecturas_pend ON lecturas (ts_origen, seq) "
                 "WHERE ts_enviado IS NULL")
    conn.commit()
    return conn


def abrir_lectura(path):
    """Conexion de SOLO LECTURA: no puede bloquear ni modificar lo que escribe el suscriptor."""
    ruta = urllib.parse.quote(str(path))
    conn = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn
