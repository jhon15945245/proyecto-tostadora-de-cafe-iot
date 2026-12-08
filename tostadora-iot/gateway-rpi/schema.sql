-- Esquema SQLite del gateway (E3). Se aplica de forma idempotente.
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS lecturas (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id     TEXT    NOT NULL,
    seq           INTEGER NOT NULL CHECK (seq >= 0),
    ts_origen     INTEGER NOT NULL,            -- epoch UTC tomado en el ESP32 al muestrear
    ts_recepcion  INTEGER NOT NULL,            -- epoch UTC al guardar en la Raspberry
    t_s           INTEGER,                     -- segundos desde el inicio del tueste
    temp_c        REAL    NOT NULL,
    setpoint_c    REAL,
    heat_pct      INTEGER CHECK (heat_pct BETWEEN 0 AND 100),
    estado        INTEGER,                     -- roast_state_t del firmware (0..7)
    prox          INTEGER CHECK (prox IN (0, 1)),
    fan_rpm       INTEGER,
    perfil        TEXT,
    UNIQUE (device_id, seq)                    -- idempotencia ante duplicados de QoS 1
);

CREATE INDEX IF NOT EXISTS idx_lecturas_dev_ts ON lecturas (device_id, ts_origen);

CREATE TABLE IF NOT EXISTS nodos (
    device_id  TEXT PRIMARY KEY,
    estado     TEXT    NOT NULL,               -- online / offline (LWT)
    last_seen  INTEGER NOT NULL                -- epoch UTC
);
