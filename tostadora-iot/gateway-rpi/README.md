# Gateway Raspberry Pi - Tostadora IoT

ESP32 --MQTT (QoS 1)--> Mosquitto --> `subscriber.py` --> SQLite --> `app.py` (pagina web)

## Archivos
| Archivo | Para que sirve | Criterio de la rubrica |
|---|---|---|
| `mosquitto/mosquitto.conf`, `mosquitto/acl` | Broker con usuario/contrasena, ACL por topic, persistencia y listener explicito | E1 |
| `subscriber.py` + `systemd/tostadora-subscriber.service` | Suscriptor como servicio (`Restart=on-failure`), reconexion automatica, valida la trama y descarta las invalidas sin caerse | E2 |
| `schema.sql` | Esquema tipado, `UNIQUE(device_id, seq)`, `ts_origen`/`ts_recepcion`, indice, WAL | E3 |
| `app.py` + `systemd/tostadora-web.service` | Pagina (tabla, estado de nodos) y consultas: rango de fechas, ultimo por nodo, promedios por hora, exportacion CSV | E4 |
| `instalar.sh`, `respaldo.sh` | Todo arranca solo tras reiniciar; NTP activo; estado online/offline (LWT) y `last_seen`; respaldo diario con retencion de 14 dias | E5 |
| `probar_publicador.py` | Simula al ESP32: 3 tramas validas, 1 duplicada, 3 invalidas | pruebas |
| `pruebas_locales.py` | 8 pruebas sin broker (`python3 pruebas_locales.py`) | pruebas |

## Instalacion (en la Raspberry)
```
cd gateway-rpi
sudo ./instalar.sh        # pide las contrasenas de 'esp32' y 'gateway' y muestra la IP al final
```
Pagina: `http://IP_DE_LA_RASPBERRY:5000`. Esa IP va en `MQTT_BROKER_URL` del ESP32.

## Trama (D1) - esquema v1
Topic de datos: `tostadora/<device_id>/datos`  |  Topic de estado (LWT, retenido): `tostadora/<device_id>/estado` = `online` / `offline`
```json
{"v":1,"device_id":"tostadora-01","seq":1234,"ts":1796260225,
 "t_s":95,"temp_c":181.5,"setpoint_c":200.0,"heat_pct":60,
 "estado":3,"prox":0,"fan_rpm":3000,"perfil":"MEDIO"}
```
| Campo | Tipo | Unidad / significado |
|---|---|---|
| `v` | entero | version del esquema (1) |
| `device_id` | texto | debe coincidir con el topic |
| `seq` | entero >= 0 | contador monotonico, **no se reinicia al reiniciar el ESP32** |
| `ts` | entero | epoch UTC en segundos, tomado al muestrear |
| `t_s` | entero | segundos desde el inicio del tueste |
| `temp_c`, `setpoint_c` | numero | grados Celsius |
| `heat_pct` | 0-100 | potencia del calentador, % |
| `estado` | 0-7 | 0 reposo, 1 precalent., 2 carga, 3 tueste, 4 manual, 5 enfriam., 6 terminado, 7 falla |
| `prox` | 0/1 | alerta de proximidad |
| `fan_rpm` | entero | rpm del ventilador |
| `perfil` | texto | nombre del perfil de tueste |

## Politica de tiempo (R2)
Un solo formato: **epoch UTC en segundos** en la SD, la trama y SQLite. La pagina muestra UTC. El desfase ESP32 -> Raspberry se mide con:
```
sqlite3 /opt/tostadora-gateway/tostadora.db "SELECT AVG(ts_recepcion - ts_origen) FROM lecturas;"
```

## Pruebas rapidas
```
python3 pruebas_locales.py
/opt/tostadora-gateway/venv/bin/python probar_publicador.py --password CLAVE_ESP32
sqlite3 /opt/tostadora-gateway/tostadora.db "SELECT device_id, seq, temp_c FROM lecturas;"
mosquitto_sub -h localhost -u gateway -P CLAVE_GW -t "tostadora/#" -v     # capturar mensajes reales (D1)
mosquitto_sub -h localhost -t "tostadora/#"                              # sin credenciales: debe ser rechazado (E1)
journalctl -u tostadora-subscriber -f                                    # log del suscriptor
sudo reboot                                                              # todo debe volver solo (E5)
```
Republicar un duplicado (E3): vuelve a correr `probar_publicador.py` con el mismo `--seq-inicial`; las filas no se duplican.

## Importante para el ESP32
- `seq` debe guardarse en NVS (o en la SD) para **no volver a 1** al reiniciar. Si se reinicia en 1, `UNIQUE(device_id, seq)` descartaria las lecturas nuevas como duplicados.
- La hora del RTC debe quedar en UTC (hoy se ajusta con la hora de compilacion, que es hora local).

## Que se probo y que no
Probado: logica del suscriptor y de la pagina (8 pruebas) y el flujo completo publicador -> broker -> suscriptor -> SQLite con un broker MQTT de prueba en Python.
**No probado:** Mosquitto real (autenticacion, ACL, persistencia), `instalar.sh`, los servicios systemd, `respaldo.sh` y la pantalla OLED de la Raspberry. Si algo falla al instalar, copia el error.
