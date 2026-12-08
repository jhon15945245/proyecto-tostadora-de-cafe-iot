# Gateway Raspberry Pi - Tostadora IoT

![Arquitectura](docs/arquitectura.svg)

```
ESP32 --MQTT QoS 1--> Mosquitto --> subscriber.py --> SQLite (WAL) --+--> app.py  (pagina web, solo lectura)
  |                                                                    |
  +-- microSD (fuente de verdad en el nodo)                            +--> thingspeak_worker.py --HTTPS--> ThingSpeak
```
Sin Internet la cadena local sigue completa; solo se acumulan pendientes de publicar. Con la Raspberry apagada o sin red, el ESP32 conserva todo en su microSD y reenvia en orden al volver.

## Archivos
| Archivo | Para que sirve | Criterios |
|---|---|---|
| `mosquitto/mosquitto.conf`, `mosquitto/acl` | Broker con usuario/clave, ACL por topic, persistencia | parcial E1 |
| `subscriber.py` + `systemd/tostadora-subscriber.service` | MQTT -> SQLite; valida la trama y descarta las invalidas sin caerse; `INSERT OR IGNORE` | parcial E2 |
| `schema.sql`, `gwdb.py` | Esquema, migracion de la cola, conexion de solo lectura | E3, P1 |
| `app.py` + `systemd/tostadora-web.service` | Pagina y API: `/api/datos?desde_id=N` (cada 5 s), tabla de 50 filas, grafica, "sin conexion", pendientes; ademas `/api/ultimo`, `/api/rango`, `/api/por_hora`, `/exportar.csv` | W1, W2, W3, P4 |
| `thingspeak_worker.py` + `systemd/tostadora-thingspeak.service` | Publicador **aparte** del suscriptor: cola persistente, `bulk_update.json`, reintentos | T1, T2, T3, P1, P2, P3 |
| `instalar.sh`, `actualizar.sh`, `configurar_thingspeak.sh` | Instalacion nueva, actualizacion de una instalacion existente, clave y canal de ThingSpeak | I2 |
| `levantar.sh`, `verificar.sh` | Relanzar tras un apagado y comprobar integridad, huecos, duplicados y cola | P3, I1 |
| `verificar_thingspeak.py` | Compara SQLite con el canal (conteos y 5 registros al azar) | I1, T3 |
| `respaldo.sh` | Respaldo diario de la base con retencion de 14 dias (cron 03:00) | E5 |
| `requirements.txt` | Dependencias de Python | I2 |
| `pruebas_locales.py`, `pruebas_thingspeak.py`, `probar_publicador.py` | Pruebas sin broker ni Internet / simulador del ESP32 | I1 |
| `docs/plan_pruebas.md` | Plan de pruebas con tabla de resultados | I1 |

## Instalacion y arranque
Instalacion nueva: `sudo ./instalar.sh` (pide las claves MQTT de `esp32` y `gateway`).
Instalacion existente (ya hay `/opt/tostadora-gateway`): `sudo ./actualizar.sh`. Hace una copia de la base antes de migrar.

Dependencias: `requirements.txt` (`paho-mqtt`, `flask`, opcional `luma.oled`); sistema: `mosquitto`, `mosquitto-clients`, `sqlite3`, `python3-venv`.

### Canal de ThingSpeak (T1)
Crear un canal con **6 campos, en este orden y con estos nombres**:

| Campo | Nombre | Unidad |
|---|---|---|
| Field 1 | Temperatura | grados C |
| Field 2 | Objetivo | grados C |
| Field 3 | Calor | % |
| Field 4 | Estado | 0 a 7 |
| Field 5 | Ventilador | rpm |
| Field 6 | Proximidad | 0 / 1 |

Luego `sudo ./configurar_thingspeak.sh` pide el **ID del canal** y la **Write API Key** y las guarda en `/etc/tostadora-gateway.env` (fuera del codigo y del repositorio; ver `.gitignore`). Revisar: `journalctl -u tostadora-thingspeak -f`.

### Arranque manual tras un apagado (P3)
Los tres servicios arrancan solos (`systemctl enable`). Para relanzar a mano y comprobar:
```
cd ~/gateway-rpi
sudo ./levantar.sh        # mosquitto -> suscriptor -> pagina -> publicador, y luego verificar.sh
```
Sin systemd, equivalente manual (cada uno en su terminal):
```
cd /opt/tostadora-gateway && set -a && source /etc/tostadora-gateway.env && set +a
venv/bin/python subscriber.py
venv/bin/python app.py
venv/bin/python thingspeak_worker.py
```
Esperado: `PRAGMA integrity_check` = ok, sin huecos ni duplicados, y los pendientes bajan hasta 0.

## Trama (D1) - esquema v1
Topic de datos: `tostadora/<device_id>/datos`  |  Estado (LWT, retenido): `tostadora/<device_id>/estado` = `online` / `offline`
```json
{"v":1,"device_id":"tostadora-01","seq":1234,"ts":1796260225,"t_s":95,"temp_c":181.5,"setpoint_c":200.0,
 "heat_pct":60,"estado":3,"prox":0,"fan_rpm":3000,"perfil":"MEDIO"}
```
`seq` es monotonico y no se reinicia al reiniciar el ESP32; `ts` es epoch UTC en segundos tomado al muestrear; `estado` 0 reposo, 1 precalent., 2 carga, 3 tueste, 4 manual, 5 enfriam., 6 terminado, 7 falla.

## Politica de tiempo (R2)
Un solo formato: **epoch UTC en segundos** en la SD, la trama y SQLite. La pagina lo muestra en la hora local del navegador. ThingSpeak recibe `created_at` = `ts_origen` (hora del RTC del ESP32), nunca la hora de envio ni la de la Raspberry. Desfase ESP32 -> Raspberry: `SELECT AVG(ts_recepcion - ts_origen) FROM lecturas;`

## Base de datos y cola de publicacion (E3, P1)
Esquema completo en `schema.sql` (`sqlite3 /opt/tostadora-gateway/tostadora.db ".schema"`). `lecturas.ts_enviado` es la cola, guardada **en disco** (nunca solo en RAM):

| Valor | Significado |
|---|---|
| `NULL` | pendiente de publicar |
| `> 0` | publicada; epoch de la confirmacion (HTTP 202). Se escribe **despues** de la respuesta exitosa (`Publicador.paso()` en `thingspeak_worker.py`) |
| `0` | omitida: historial anterior a la cola (la migracion lo marca asi). Para publicarlo: `UPDATE lecturas SET ts_enviado = NULL WHERE ts_enviado = 0;` |
| `-1` | ThingSpeak la rechazo incluso enviada sola; no se reintenta |

## Estrategia de publicacion (T2, T3, P2)
- El muestreo es ~1 dato/s y ThingSpeak admite 1 peticion cada 15 s: **no se promedia ni se descarta nada**. Todo se publica en **lotes** (`bulk_update.json`, hasta 960 registros, minimo 15 s entre lotes), en orden de `ts_origen`, con `created_at` original. En operacion normal cada lote lleva ~15 registros; tras un corte de Internet se envian 960 por lote hasta ponerse al dia.
- Reintentos con espera creciente: 15, 30, 60, 120, 240, 300 s. Un timeout o la falta de Internet nunca detienen el suscriptor MQTT ni la pagina.

| Respuesta | Que hace el publicador |
|---|---|
| 200 / 202 | marca el lote como publicado |
| 0 en el cuerpo, 400 / 422 | rechazo: divide el lote hasta aislar el registro malo, que se marca `-1` |
| 401 / 403 | clave o canal incorrectos: lo registra, estado `clave_invalida`, reintenta cada 5 min |
| 429 | limite de tasa: espera al menos `Retry-After` |
| timeout, sin red, 5xx | espera creciente y reintenta; nada se marca |

Limitacion conocida: la entrega es "al menos una vez". Si ThingSpeak procesa un lote pero la respuesta se pierde, ese lote se reenvia y puede duplicarse en el canal (en SQLite nunca hay duplicados). Revisa tambien el limite anual de mensajes de tu cuenta de ThingSpeak.

## Que se probo y que no
Probado sin hardware: 14 pruebas del gateway (`python3 pruebas_locales.py`), 12 del publicador contra un servidor HTTP falso (`python3 pruebas_thingspeak.py`: 202, 429, 401, 400, respuesta 0, 500, timeout, sin Internet, lotes de 960, reanudar tras reiniciar, sin hora en la Raspberry) y la pagina en Chromium real (actualiza cada 5 s sin recargar, solo pide registros nuevos, avisa "sin conexion", se recupera sola, avisa si la base no esta disponible, 0 errores de JavaScript).
**No probado:** ThingSpeak real, Mosquitto real, los servicios systemd, la ejecucion en la Raspberry de `actualizar.sh`, `levantar.sh` y `verificar.sh` (solo se comprobo su sintaxis) y la OLED. Los resultados reales van en `docs/plan_pruebas.md`.
