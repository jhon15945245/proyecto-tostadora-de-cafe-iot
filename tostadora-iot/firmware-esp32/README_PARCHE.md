# Parche: WiFi + MQTT + reenvio desde la SD (firmware de la tostadora)

Descomprime este zip **dentro de la carpeta `firmware`** de tu proyecto, aceptando reemplazar los archivos existentes.

## Archivos nuevos
| Componente | Para que sirve | Criterio |
|---|---|---|
| `components/svc_clock` | RTC como reloj UTC (`svc_clock_epoch()`), valida el flag OSF | R1, R2 |
| `components/svc_store` | `seq` persistente en NVS, ultimo `seq` confirmado (PUBACK), candado de la SD | C2, D3 |
| `components/svc_outbox` | Lee los CSV de la SD en orden y arma la trama JSON (logica pura, probada en el PC) | D1, D3 |
| `components/svc_mqtt` | WiFi con reintento creciente, SNTP -> RTC, MQTT QoS 1 + LWT + keepalive + reconexion con backoff, reenviador | D1, D2, D3, R2 |
| `host_tests/` | Pruebas de la logica pura en el PC (`./correr_pruebas.sh`, necesita gcc) | pruebas |

## Archivos modificados
- `components/roast_types/include/roast_types.h`: `log_entry_t` ahora lleva `ts` y `seq`.
- `components/svc_roast_manager/svc_roast_manager.c` (+ CMakeLists): el `ts` (epoch UTC) se toma **en el instante de la muestra**.
- `components/svc_logger/svc_logger.c` (+ CMakeLists): fila `seq,ts,...`, archivos `S<seq>.CSV`, rotacion a los 128 KB, `fflush`+`fsync` con medicion del tiempo de escritura, si la SD falla o se retira las filas quedan en RAM (hasta 512) y se remonta sola cada 3 s.
- `main/main.c` (+ CMakeLists): inicia NVS, reloj, estado persistente y la red; el RTC ahora se ajusta en UTC.

## Pasos
1. Abre `components/svc_mqtt/include/net_config.h` y pon `NET_WIFI_PASS` y `NET_MQTT_PASS` (la red `Tugo`, la IP `10.227.1.4` y el usuario `esp32` ya vienen puestos). No subas este archivo a un repositorio con claves reales.
2. Compila y graba con tu flujo de siempre: `idf.py -p COM6 build flash monitor`. La primera compilacion descarga el componente MQTT (necesita internet en el PC).
3. Para pruebas sin tostar, activa en `menuconfig` el modo banco de pruebas (`BENCH_SIMULATE_SENSOR`); el calentador queda deshabilitado.

## La hora (importante)
El RTC ahora guarda **UTC**. Tu RTC todavia tiene hora local (se ajusto con la hora de compilacion), asi que:
- Si el WiFi tiene internet, SNTP lo corrige solo a los pocos segundos de conectar (el log dice "SNTP ajusto el RTC").
- Si no hay internet: pon `RTC_SET_FROM_BUILD 1` en `main.c`, graba una vez y vuelve a ponerlo en 0; o usa la tecla `t` del monitor serie y escribe la hora **en UTC** (Colombia = hora local + 5 h).

## Formato en la SD
`S0000001.CSV` (el numero es el primer `seq` del archivo). Encabezado:
`seq,ts,t_s,temp_c,objetivo_c,calor_pct,estado,proximidad,ventilador_rpm,perfil` (`ts` = epoch UTC). Los archivos viejos `MMDDHHMM.csv` se ignoran, puedes dejarlos o borrarlos.

## Pruebas de la rubrica (que mostrar)
1. **Sin WiFi:** apaga el AP 5 min con un tueste (o el banco de pruebas) en marcha, vuelve a encenderlo y compara en la Raspberry: `sqlite3 /opt/tostadora-gateway/tostadora.db "SELECT COUNT(*), MIN(seq), MAX(seq) FROM lecturas;"` con las filas de la SD (`f` en el monitor serie). No debe haber huecos.
2. **Raspberry apagada:** `sudo reboot` en la Raspberry durante la prueba; el ESP32 sigue guardando en la SD y reenvia al volver.
3. **LWT:** apaga el AP o el broker; en la Raspberry `mosquitto_sub -h localhost -u gateway -P CLAVE -t "tostadora/#" -v` muestra `.../estado offline` (retenido) y `online` al volver.
4. **SD retirada:** sacala y reinsertala en operacion; el log dice que se desmonta y se vuelca lo retenido al recuperarla.
5. **Corte de energia del ESP32:** al reencender el `seq` continua (no vuelve a 1) y no se repiten datos en SQLite.
6. **Desfase:** `sqlite3 ... "SELECT AVG(ts_recepcion - ts_origen) FROM lecturas;"`.

## Limites y avisos
- **No se compilo con ESP-IDF v6.0.2** (no lo tengo aqui). Revise la sintaxis con cabeceras simuladas y probe la logica pura en el PC, pero los nombres exactos de la API de WiFi/MQTT/SNTP/FAT pueden diferir en v6. Si compilar da errores, copia el primero completo. Si dice que no encuentra `mqtt_client.h`, agrega `espressif__mqtt` a `REQUIRES` de `components/svc_mqtt/CMakeLists.txt`.
- Si borras toda la flash (`erase-flash`), el `seq` vuelve a 1 pero la SD y la base de la Raspberry conservan los viejos: los nuevos se descartarian como duplicados. Si lo haces, vacia tambien la SD y la tabla `lecturas`.
- Si la SD falla mas de ~8 min (512 filas a 1 Hz), se pierden las filas mas antiguas retenidas en RAM (el log lo avisa).
- Solo se registra mientras hay un tueste activo (igual que antes).
- Las filas con `ts = 0` (RTC invalido) quedan en la SD pero no se envian.
