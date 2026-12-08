# Plan de pruebas extremo a extremo (I1)

Rellena la columna "Resultado obtenido" mientras haces cada prueba. Antes de empezar, anota `./verificar.sh` (conteos iniciales).

**Como cortar solo Internet y dejar la LAN (P2):** en la Raspberry, `sudo iptables -I OUTPUT -p tcp --dport 443 -j DROP` (la conexion MQTT al broker, puerto 1883, sigue funcionando). Para restablecer: `sudo iptables -D OUTPUT -p tcp --dport 443 -j DROP`.

| ID | Prueba | Como hacerla | Resultado esperado | Resultado obtenido | Criterios |
|---|---|---|---|---|---|
| 1 | Operacion normal | Tueste activo 3 min. `SELECT AVG(ts_recepcion - ts_origen) FROM lecturas WHERE ts_recepcion - ts_origen < 60;` | Latencia muestra -> SQLite de pocos segundos | ___ s | R2, F1 |
| 2 | Publicacion normal | `journalctl -u tostadora-thingspeak -f`; canal visible en thingspeak.com | Un lote confirmado cada ~15 s, pendientes cerca de 0 | ___ | T1, T2 |
| 3 | Corte de Internet (N min) | Anotar `COUNT(*)` y pendientes. Bloquear el puerto 443 durante N = ___ min | Pagina y SQLite siguen actualizandose; pendientes suben; el log muestra reintentos 15, 30, 60 s... sin caerse | pendientes al final: ___ | P2, P4, T2 |
| 4 | Puesta al dia | Restablecer Internet y cronometrar hasta pendientes = 0 | Envia todo en orden, lotes de hasta 960, >= 15 s entre lotes | tiempo: ___ s | P2, I1 |
| 5 | Conteos SQLite vs ThingSpeak | `python3 verificar_thingspeak.py --desde "..." --hasta "..."` | COINCIDEN y 5 registros al azar con OK | SQLite ___ / canal ___ | T3, I1 |
| 6 | Apagado de la Raspberry con pendientes | Con pendientes en cola, **desconectar la alimentacion**; volver a conectar; `sudo ./levantar.sh` | `integrity_check` = ok; reanuda sin pendientes perdidos ni duplicados; no reenvia toda la base | integridad: ___ / pendientes antes ___ despues ___ | P3, E5 |
| 7 | Conteos tras el apagado | `./verificar.sh` y `verificar_thingspeak.py` | 0 huecos, 0 duplicados, conteos coinciden | huecos ___ dup ___ | I1, P3 |
| 8 | Robustez de la pagina | Pagina abierta; `sudo systemctl stop tostadora-web`, esperar 15 s, `start` | Aviso "Sin conexion con el servidor" y se recupera sola | ___ | W3 |
| 9 | Actualizacion cada 5 s | DevTools -> Red; insertar una fila nueva | Peticion `/api/datos?desde_id=N` cada 5 s; fila y grafica nuevas en <= 5 s | ___ s | W2, W1 |
| 10 | Clave fuera del codigo | `grep -rn "THINGSPEAK_API_KEY=" .` en el repositorio | Sin resultados (solo en `/etc/tostadora-gateway.env`) | ___ | T1 |
| 11 | Arranque desde el README | Un companero sigue el README tras el apagado | Sistema operativo sin ayuda | ___ | I2 |

## Tabla de resultados para entregar
| Prueba | N minutos sin Internet | Registros en SQLite | Registros en ThingSpeak | Huecos | Duplicados | Puesta al dia (s) |
|---|---|---|---|---|---|---|
| Corte de Internet | ___ | ___ | ___ | ___ | ___ | ___ |
| Apagado de la Raspberry | - | ___ | ___ | ___ | ___ | ___ |
