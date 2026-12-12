# Tostadora de cafe - ESP32 + FreeRTOS (ESP-IDF)

Version con: termocupla (MAX6675), sensor infrarrojo de proximidad (TCRT5000), microSD,
teclado analogico de 5 botones, pantalla OLED y resistencia calefactora (SSR).

> **No fue compilado ni probado en una placa real** (el entorno donde se escribio no tiene ESP-IDF).
> Solo se reviso la sintaxis con cabeceras simuladas. Si el primer `build` da un error, copialo y se corrige.

---------------------------------------------------------------------------------------------------

## 1. CONEXIONES

**Todas las masas (GND) deben estar unidas: ESP32, sensores, OLED, SD, SSR (lado de control).**

| Componente | Pin del modulo | Pin del ESP32 | Notas |
|---|---|---|---|
| **OLED I2C** (SSD1306/SH1106) | VCC | 3V3 | |
| | GND | GND | |
| | SDA | **GPIO21** | |
| | SCL | **GPIO22** | Direccion 0x3C. Si es de 1.3" (SH1106) pon `OLED_COL_OFFSET 2` en main.c |
| **RTC DS3231** (reloj) | VCC | 3V3 | Comparte el bus I2C con el OLED (cada uno tiene su direccion: OLED 0x3C, RTC 0x68) |
| | GND | GND | |
| | SDA | **GPIO21** | El mismo cable/pin del OLED |
| | SCL | **GPIO22** | El mismo cable/pin del OLED. Los pines 32K y SQW no se usan |
| **MAX6675** (termocupla K) | VCC | 3V3 | |
| | GND | GND | |
| | SCK | **GPIO14** | |
| | SO | **GPIO13** | |
| | CS | **GPIO26** | La termocupla va en los bornes T+ / T-. Si al calentar la temperatura baja, invierte los cables |
| **DS18B20** (solo pruebas) | VCC (rojo) | 3V3 | NO sirve para tostar: mide solo hasta 125 C |
| | GND (negro) | GND | |
| | DATA (amarillo/blanco) | **GPIO4** | Con una resistencia de **4,7 kohm entre DATA y 3V3** (los modulos tipo KY-001 ya la traen) |
| **Modulo microSD** (SPI) | VCC | 5V (VIN) | Si el modulo tiene regulador y adaptador de nivel (casi todos). Si no, 3V3 |
| | GND | GND | |
| | MOSI | **GPIO23** | |
| | MISO | **GPIO19** | |
| | SCK | **GPIO18** | |
| | CS | **GPIO5** | Tarjeta FAT32 (hasta 32 GB) |
| **Teclado analogico 5 botones** | VCC | 3V3 | |
| | GND | GND | |
| | OUT | **GPIO34** | Solo entrada. Los niveles ya vienen calibrados (menuconfig) |
| **TCRT5000** (infrarrojo) | VCC | 3V3 | |
| | GND | GND | |
| | AO | **GPIO36 (VP)** | Salida ANALOGICA. DO no se usa |
| **Buzzer activo** | S / signo + | **GPIO25** | Modulo de buzzer con transistor. Si es un buzzer suelto, usa un transistor NPN |
| **Ventilador AUB0812VH** (12 V, 3 cables) | rojo | +12 V de la fuente, **pasando por el contacto del canal 2 del rele** (COM2 a +12 V, NO2 al rojo) | Conmuta el positivo del ventilador |
| | negro | GND de la fuente (unido al GND de la ESP32) | |
| | amarillo (tacometro) | **GPIO32**, con una resistencia de **10 kohm entre ese cable y 3V3** | NUNCA la resistencia a 12 V: dana la ESP32 |
| **Canal 2 del modulo de rele** | IN2 | **GPIO27** | VCC y GND como el canal 1 |
| **Motor del tambor TY-50B (110 V AC)** en el **canal 3 del modulo de rele** | IN3 | **GPIO33** | Rele activo en bajo, igual que el ventilador. VCC y GND como los otros canales |
| | COM3 | **Fase (L)**, despues de un **fusible de 0,5 A** | Voltaje de red |
| | NO3 | Un cable del motor | Usa el contacto NO, nunca el NC |
| | Otro cable del motor | **Neutro (N)** | El motor no se une a ningun GND de la electronica |
| | Carcasa del motor y estructura | **Tierra (PE)** | |
| *(opcional, no instalado)* **Sensor de giro Hall (A3144) o reed + iman** | VCC / GND / OUT | 3V3 / GND / **GPIO35** | **10 kohm entre OUT y 3V3**: GPIO35 no tiene pull-up interno. Iman y sensor en el lado FRIO del eje. Se activa en `menuconfig` |
| **SSR (resistencia)** | ver abajo | **GPIO17** | Ver esquema de abajo |

### Resistencia calefactora (SSR)

El ESP32 entrega pocos mA por pin. Para manejar el SSR con seguridad usa un transistor NPN:

```
                         +5V
                          |
                      SSR (+)  entrada de control
                      SSR (-)
                          |
                     colector
 GPIO17 --[1 kohm]-- base   (NPN, ej. 2N2222 o BC337)
                     emisor
                          |
                         GND

 GPIO17 ---[10 kohm]--- GND     <- resistencia pull-down OBLIGATORIA: mantiene el SSR apagado
                                   mientras el ESP32 arranca o se reinicia
```

Con esto, GPIO17 en alto = resistencia encendida. (Si usas un modulo de rele/SSR con optoacoplador
y entrada de 3.3 V ya preparado, conectalo directo a GPIO17, GND y VCC, y deja el pull-down.)

### Alternativa: modulo de rele mecanico de 4 canales (5 V)

Se elige en `idf.py menuconfig` -> **Tostadora - Salida del calentador**:
SSR, rele ACTIVO EN BAJO (lo mas comun) o rele ACTIVO EN ALTO.

| Pin del modulo | Va a |
|---|---|
| VCC | 5V (pin VIN de la placa, con el USB conectado) |
| GND | GND comun con la ESP32 |
| IN1 | **GPIO17** (los canales IN2 a IN4 quedan libres) |
| JD-VCC (si el modulo lo trae) | Dejar el puente puesto (alimenta las bobinas desde VCC) |

Lado de la resistencia (voltaje de red): **fase -> COM del canal 1; NO del canal 1 -> resistencia -> neutro.**
Usa el contacto NO (normalmente abierto), nunca el NC.

**Como saber si tu modulo es activo en bajo o en alto (sin la ESP32 y sin carga de red):**
alimenta solo VCC y GND del modulo y toca el pin IN1 con un cable a GND. Si el rele hace clic y se
enciende su LED, es **activo en bajo**. Si no pasa nada, prueba tocando IN1 con VCC (5 V): si ahora
responde, es **activo en alto**.

- Con el rele, el ciclo es de 10 s (configurable) y hay un minimo de 1 s encendido/apagado: por debajo
  del 10 % de potencia el rele no se enciende, y por encima del 90 % queda encendido todo el ciclo.
- Con modulo ACTIVO EN BAJO **no pongas la resistencia de 10 kohm a GND** del esquema del SSR: lo encenderia al arrancar.
- El monitor muestra cada 10 s cuantas veces se ha encendido el rele desde el arranque.
- Tu resistencia (74 ohm a 110 V) consume unos 163 W y 1,5 A: el rele de 10 A la maneja con holgura.

### SEGURIDAD ELECTRICA (leer antes de enchufar nada)

- La resistencia y el **motor del tambor (TY-50B)** trabajan a **voltaje de red**. Un error puede causar quemaduras, incendio o electrocucion.
- Haz las pruebas **en este orden**:
  1. Sin carga: mira que el LED del SSR (o un LED con resistencia en su lugar) encienda y apague.
  2. Con una carga pequena de bajo voltaje o una lampara.
  3. Solo al final con la resistencia real, **supervisada** y con el tambor vacio.
     El motor del tambor se prueba **antes** que la resistencia (ver la seccion Tambor).
- Pon un **fusible** y un **fusible termico (corte por sobretemperatura)** en serie con la resistencia.
  Es una proteccion **independiente del software**: si el codigo falla, el termico corta igual.
- Usa un SSR con disipador, caja cerrada, y la **carcasa metalica conectada a tierra**.
- El SSR y el rele del motor siempre en la linea **viva (fase)**.
- El motor del tambor lleva su propio **fusible de 0,5 A** y su carcasa a **tierra (PE)**.

### Sobre el sensor infrarrojo TCRT5000

Detecta objetos a solo **1 a 2,5 cm**. Sirve para avisar que algo toca o casi toca una zona
(por ejemplo, la manija o la carcasa). **No** detecta una persona que se acerca desde lejos.
Montalo **lejos del calor** (maximo ~85 C) apuntando a la zona que quieres vigilar.
Para detectar personas a mas distancia, considera un sensor PIR (HC-SR501) o un ultrasonico/ToF.

---------------------------------------------------------------------------------------------------

## 2. COMO COMPILAR Y GRABAR

```
cd tostadora_v3
idf.py set-target esp32
idf.py -p COM6 build flash monitor
```

(Cambia COM6 por tu puerto. Comprueba al final de la grabacion que salgan `Wrote ... bytes` y
`Hash of data verified`.) Salir del monitor: `Ctrl+]`.

Opciones al inicio de `main/main.c`: `ENABLE_KEYPAD`, `ENABLE_SERIAL_KEYS`, `OLED_COL_OFFSET`.
Valores de seguridad y del sensor: `idf.py menuconfig` -> menus "Tostadora - ...".

---------------------------------------------------------------------------------------------------

## 3. PLAN DE PRUEBAS (en este orden, con el SSR/resistencia DESCONECTADOS de la red)

1. **OLED:** debe mostrar "TIPO DE TUESTE" con la lista. Si sale en blanco: revisa SDA/SCL y la direccion.
   Si la imagen sale corrida 2 columnas: `OLED_COL_OFFSET 2`.
2. **Teclado:** ARR/ABA cambia la seleccion. Si no responde, activa `ENABLE_SERIAL_KEYS` y usa w/s/e en el monitor.
3. **Termocupla:** en el monitor, cada 2 s: `temp=xx.xx C (ok)`. Calienta la punta con la mano: debe subir.
   Desconecta la termocupla: en ~1 s debe decir `FALLA` y la pantalla mostrar "SIN SENSOR".
4. **Proximidad:** mira `prox_raw` en el monitor. Anota el valor sin nada cerca y con la mano a 1 cm.
   Pon el umbral en medio en `menuconfig` (PROX_THRESHOLD). Si el valor SUBE al acercarte, desmarca `PROX_ACTIVE_LOW`.
5. **SD:** con la tarjeta puesta, la pantalla de seleccion muestra `SD:OK`. Al iniciar un tueste se crea un archivo `.CSV` (con RTC: `MMDDHHMM.CSV`, p. ej. `10081530.CSV`; sin RTC: `T0001.CSV`).
6. **Calentador (sin red):** inicia un tueste y mira el LED del SSR: debe pulsar segun `Q:xx%`.
6b. **Tambor (motor TY-50B):** primero con el **canal 3 sin el motor conectado**: pulsa `m` en el monitor y mira que el LED del rele se encienda y se apague.
   Luego con el motor, sin granos y con la resistencia DESCONECTADA: debe girar ~1 vuelta por segundo. Repite la orden 5 a 10 veces y anota el sentido en que arranca.
   Con granos, comprueba que no se detiene. En el monitor, cada 10 s: `tambor: ENCENDIDO, giro dado por bueno (sin sensor...)`.
7. **Seguridad:** con el tueste en marcha, desconecta la termocupla: el SSR debe apagarse al instante y sonar el buzzer.
8. Solo entonces, prueba con la resistencia real.

### Sensor de temperatura: MAX6675 o DS18B20

`idf.py menuconfig` -> **Tostadora - Sensor de temperatura**:

| Opcion | Rango | Uso |
|---|---|---|
| **MAX6675 + termocupla tipo K** (por defecto) | hasta 1024 C | El tueste real |
| **DS18B20** | -55 a 125 C | SOLO pruebas con temperaturas bajas (ambiente, agua tibia) |

Con el DS18B20 el limite de seguridad baja a **100 C** (para no danar el sensor), asi que un tueste
completo es imposible: el precalentamiento pide 120 C y el sistema pasara a FALLA al llegar a 100 C.
**Nunca pongas el DS18B20 dentro del tambor ni cerca de la resistencia.** Al llegar la termocupla,
vuelve a elegir MAX6675.

### Ver los datos sin sacar la SD (monitor serial)

- Cada fila que se guarda tambien sale por el monitor, con el prefijo `CSV,` (se puede copiar y pegar en Excel).
- Con el monitor abierto, pulsa **`f`**: muestra los archivos de la tarjeta y el contenido del ultimo CSV
  entre `===== INICIO ... =====` y `===== FIN =====`. Solo funciona con ningun tueste en curso.

### Ventilador (12 V, 3 cables, encendido y apagado)

Se elige en `idf.py menuconfig` -> **Tostadora - Ventilador** (canal de rele activo en bajo por defecto,
o "sin ventilador" para desactivarlo todo).

**Cuando se enciende:** al iniciar un tueste, durante todo el tueste, el enfriamiento y las fallas; y en
reposo mientras el tambor pase de 60 C (se apaga al bajar de 55 C). Asi, tras un reinicio con el tambor
caliente, el ventilador arranca solo.

**Interbloqueo del calentador:** la resistencia solo se enciende si el ventilador esta GIRANDO. Si hay que
calentar y no gira en unos 6 s, el sistema pasa a FALLA ("Ventilador sin giro"). En la pantalla de tueste:
`V*` gira, `V!` encendido sin comprobar el giro, `V-` apagado.

**Primera vez (el cable amarillo):** no se sabe si tu modelo da pulsos de tacometro o una alarma de
rotor bloqueado. Con el ventilador encendido, el monitor imprime cada 2 s:
`ventilador encendido: N pulsos/s => ~M rpm`. Usa la tecla **`v`** del monitor (en reposo) para encenderlo
y apagarlo sin iniciar un tueste.
- N de unas decenas o mas y estable -> es tacometro: dejalo en "Pulsos" (por defecto).
- N = 0 con el ventilador girando -> revisa la resistencia de 10 kohm y el cable, o no es tacometro:
  elige "No se usa" en menuconfig (el giro no se comprueba: MENOS SEGURO).
- Si el tacometro da una cantidad distinta de pulsos por vuelta, ajusta "Pulsos por vuelta".

**Ruido en el tacometro:** se ignoran pulsos demasiado seguidos y se descartan lecturas imposibles (mas de 8000 rpm por defecto): un cable amarillo suelto o sin resistencia de 10 kohm da pulsos falsos y NO cuenta como giro.

**Velocidad:** es fija y la define el voltaje de la fuente regulable (el ventilador trabaja a 12 V; no pases de 13,8 V).
**Temperatura:** el ventilador solo aguanta unos 60 C: no debe quedar en el aire caliente ni pegado a la resistencia.
**Potencia:** con una resistencia de 163 W y un ventilador de ~40 CFM, el aire solo sube unos 7 C. Para calentar el
aire a unos 200 C hace falta mucha mas potencia o un flujo muy pequeno.

### Tambor (motor AC sincrono TY-50B con rele)

Se configura en `idf.py menuconfig` -> **Tostadora - Tambor**:

| Opcion del menu | Cuando usarla |
|---|---|
| **Motor AC sincrono (TY-50B) con rele ACTIVO EN BAJO** (por defecto) | El motor real, canal 3 del modulo de rele |
| Motor AC ... rele ACTIVO EN ALTO | Si tu modulo de rele es activo en alto (pon 10 kohm de GPIO33 a GND) |
| Motor DC (TT) con L298N | El motor de prueba anterior (ya no hace falta con el TY-50B) |
| Sin motor | No se mueve ni se vigila el tambor |

> Si ya tenias un `sdkconfig` generado, conserva la opcion anterior (L298N): abre `idf.py menuconfig` y elige el motor AC, o borra `sdkconfig` y vuelve a compilar.

**Que es el TY-50B:** motor sincrono de iman permanente, 110-120 V AC, <=4 W, 50/60 rpm (**60 rpm a 60 Hz** = 1 vuelta por segundo, 50 rpm a 50 Hz).
Por eso el codigo cambia respecto al motor TT:

- **La velocidad es fija.** No hay PWM, ni pulso de arranque, ni rampa: solo se enciende y se apaga con el rele.
- **El sentido (CW/CCW) no lo elige la ESP32.** En este tipo de motores suele depender de como arranca el rotor. Probalo energizandolo varias veces:
  si el tambor funciona en ambos sentidos no importa. El sensor de giro, si se instala, funciona en cualquier sentido.
- **Montalo lejos del calor del tambor** (tiene engranajes plasticos): eje largo o acople aislante.
- Un sincrono trabado **no se detiene limpio**: pierde el sincronismo y se queda vibrando. Por eso el giro se vigila (ver abajo).

| Estado | Tambor |
|---|---|
| Menu, o terminado con el tambor frio | Parado |
| Precalentamiento, tueste, enfriamiento y falla | Girando |
| Tambor sobre 60 C en cualquier estado | Girando hasta bajar de 55 C |

**Reglas de seguridad (conviven con las del calentador y el ventilador):**

- **Interbloqueo:** la resistencia solo se enciende si el giro esta **dado por bueno** (y, como siempre, si el ventilador gira).
  Dar por bueno el giro significa:
  - **Sin sensor (por defecto):** ya paso el tiempo de arranque (`DRUM_SPINUP_MS`, 3 s) desde la orden de girar.
  - **Con sensor Hall/reed:** llegan pulsos a una velocidad creible (entre `DRUM_MIN_RPM` y `DRUM_MAX_RPM`, 40 a 90 por defecto).
    Pulsos demasiado juntos se descartan como ruido, y si pasan ~2 s sin pulsos se considera que se detuvo.
- Mientras el giro no este dado por bueno, el calor se pone en 0 al instante. Si no se confirma en el tiempo de arranque + 3 s -> **FALLA "Tambor sin giro"**
  (calentador apagado, buzzer, `EVT_FAULT_DRUM`). En pantalla: `T*` girando, `T!` esperando confirmacion (mensaje "Esperando tambor"), `T-` parado.
- **Falla (cualquiera) o sobretemperatura:** resistencia apagada al instante, alarma del buzzer, y **ventilador y tambor siguen
  girando** hasta que el tambor baje de 55 C, para enfriar la resistencia y los granos.
  **Excepcion (solo con sensor):** si la falla es que el tambor NO gira, pasados `DRUM_STALL_CUT_S` (10 s) se corta el rele del motor para no dejarlo
  forzado y trabado (no enfriaria nada). El ventilador y la alarma siguen. Reiniciar la falla (OK largo) vuelve a habilitar el motor.
- **Reinicio de la ESP32:** el rele arranca APAGADO (pin en colector abierto). Unos segundos despues, si el tambor sigue sobre 60 C, vuelve a encenderse solo.
- **Prueba:** con el monitor abierto y en reposo, la tecla **`m`** enciende/apaga el tambor. Con sensor, el monitor muestra cada 2 s las rpm medidas.

**Limite del modo sin sensor (el actual):** el programa solo sabe que *mando* girar, no que *gira*. Si los granos trabaran el tambor o se suelta el acople,
el motor queda parado con la resistencia encendida y el codigo no se entera. Respaldos independientes del software:

1. El **fusible termico** en serie con la resistencia (corta aunque el codigo falle).
2. **Antes de cada tueste**, enciende el tambor con la tecla `m`, con la carga real, y mira que gire parejo. Vigila la tostadora mientras trabaja.

**Sensor de giro (opcional, para cuando lo consigas):** iman pequeno en el eje + Hall A3144 (o reed) en el lado frio, **GPIO35** con **10 kohm a 3V3**.
En `menuconfig` -> Tambor -> *Sensor de giro* elige "Sensor Hall o reed con iman". Si el sensor esta en un eje con reduccion respecto al motor,
ajusta pulsos por vuelta y los limites de rpm. Si dice "sin giro creible", revisa iman, orientacion del Hall y la resistencia de 10 kohm.

**Opcion antigua (motor TT con L298N):** se conserva en el menu. Usa ENA (GPIO16, PWM), IN1 (GPIO33), IN2 a GND, pilas de 6 a 8 V, 10 kohm de ENA y de IN1 a GND y
100 nF entre los bornes del motor. Con ella `DRUM_SPEED_PCT`, el pulso de arranque y la rampa siguen funcionando como antes, y el giro se da por bueno en cuanto hay potencia.
GPIO16 se usa en la ESP32-WROOM; en los modulos WROVER (con PSRAM) ese pin no esta disponible.

### Banco de pruebas (sin termocupla)

Para probar interfaz, SD y RTC antes de tener la termocupla: `idf.py menuconfig` ->
**Tostadora - Seguridad y control** -> marcar **BANCO DE PRUEBAS**. La temperatura se simula y
el pin del calentador queda bloqueado en bajo. **Desmarcarlo antes de usar la tostadora de verdad.**
(Con `sdkconfig` ya generado hay que usar menuconfig; o borrar `sdkconfig` tras poner
`CONFIG_BENCH_SIMULATE_SENSOR=y` en `sdkconfig.defaults`.)

### Reloj (RTC DS3231)

- Es **opcional**: si no esta conectado, el sistema arranca igual y registra sin fecha.
- **Primera vez:** si el RTC perdio la hora (pila nueva), se ajusta solo con la hora de compilacion.
  Esa hora puede estar atrasada ~1 minuto. Para ajustarla **exacta**, abre el monitor, pulsa `t`
  y escribe `2026-10-08 15:30:00` + Enter.
- **Forzar el ajuste:** pon `RTC_SET_FROM_BUILD 1` en `main.c`, graba una vez y vuelvelo a `0`.
- Cada 10 s el monitor muestra `RTC: AAAA-MM-DD HH:MM:SS`.
- Con RTC, el CSV tiene la columna `fecha_hora` y el archivo se llama con mes, dia, hora y minuto.
- Los nombres usan el formato corto 8.3 porque FATFS no activa los nombres largos por defecto.
- Si tu modulo usa pila CR2032 (no recargable) y tiene un circuito de carga (tipico ZS-042), puede
  calentar la pila: retira el diodo o la resistencia de carga o usa una pila LIR2032 recargable.

---------------------------------------------------------------------------------------------------

## 4. SEGURIDAD EN EL SOFTWARE (que protege y como)

| Situacion | Reaccion |
|---|---|
| Termocupla desconectada o sin lectura (en cualquier fase con calor) | FALLA: calentador apagado, buzzer rapido, pantalla de falla |
| Temperatura > `SAFETY_MAX_TEMP_C` (250 C por defecto) | FALLA: igual que arriba |
| La tarea de control se cuelga | El **watchdog de tareas** reinicia el ESP32 |
| Nadie actualiza la potencia en 2 s | El calentador se apaga solo (**hombre muerto** en `drv_heater`) |
| Hay que calentar y el giro del tambor no esta dado por bueno (arranque + 3 s) | FALLA "Tambor sin giro": calentador apagado, alarma |
| Con sensor: el tambor se detiene en pleno tueste (sin pulsos ~2 s) | Calor a 0 al instante; si no vuelve, FALLA. A los 10 s se corta el rele del motor trabado |
| Falla o sobretemperatura | Ventilador y tambor siguen girando hasta bajar de 55 C |
| Se reinicia el ESP32 | El pin arranca en bajo; el pull-down de 10 kohm mantiene el SSR apagado |
| Algo cerca del TCRT5000 | Franja "CUIDADO: CALIENTE" + pitido. Con `SAFETY_PROX_CUTS_HEATER` tambien apaga el calor |

Reiniciar tras una falla: **OK largo**, solo si la termocupla responde y la temperatura bajo del limite.

---------------------------------------------------------------------------------------------------

## 5. ESTRUCTURA Y USO DE FREERTOS

| Tarea | Core | Prio | Que hace |
|---|---|---|---|
| heater | 1 | 6 | Ventana de 2 s para el SSR + hombre muerto |
| sensor | 1 | 5 | MAX6675 cada 300 ms, TCRT5000 cada 100 ms |
| roast_mgr | 1 | 4 | Maquina de estados, control PI, seguridad |
| ui_input | 0 | 3 | Teclado -> eventos corta/larga |
| ui_screens | 0 | 3 | Pantallas del OLED |
| logger | 0 | 2 | CSV en la SD |
| buzzer | 1 | 2 | Alarmas y pitido de tecla |
| drum | 1 | 3 | Motor TT: pulso de arranque y rampa del PWM. Motor AC con sensor: diagnostico de rpm cada 2 s (la tarea no existe en AC sin sensor) |
| fan | 1 | 3 | Cuenta pulsos del tacometro del ventilador |

| Mecanismo | Donde | Para que |
|---|---|---|
| **Cola (8)** `s_input_q` | teclado -> ui_screens | No perder pulsaciones |
| **Cola (8)** `s_cmd_q` | ui_screens -> roast_mgr | Ordenes (START, STOP...) |
| **Cola (16)** `s_log_q` | roast_mgr -> logger | La SD es lenta: la cola absorbe la espera |
| **Buzon (cola de 1, overwrite)** `s_status_q` | roast_mgr -> ui_screens | La UI solo necesita el ultimo estado |
| **Buzon (cola de 1, overwrite)** `s_sample_q` | sensor -> roast_mgr | El control solo necesita la ultima lectura |
| **Semaforo binario** `s_sample_sem` | sensor -> roast_mgr | "Hay temperatura nueva": despierta el control |
| **Mutex** | drv_heater | Protege la potencia compartida entre roast_mgr y la tarea heater |
| **Grupo de eventos** `s_events` | sensor / roast_mgr / logger -> buzzer / ui | Alarmas: EVT_PROX, EVT_FAULT_*, EVT_SD_OK |
| **Notificacion de tarea** | ui_screens -> buzzer | Pitido corto de tecla (la via mas ligera) |
| **Watchdog de tareas** | roast_mgr | Reinicia si el control se cuelga |

Capas (cada carpeta de `components/` es una "clase"):

```
board_pins, roast_types ........ base (pines y mensajes compartidos)
drv_adkey, drv_oled, drv_max6675,
drv_tcrt5000, drv_heater,
drv_fan, drv_drum .............. drivers (hablan con el hardware)
svc_sensor, svc_roast_profiles,
svc_roast_manager, svc_logger,
svc_buzzer ..................... servicios (la logica)
ui_input, ui_screens ........... interfaz de usuario
main ........................... solo ensambla
```

Nota: los componentes nuevos solo tienen `create` (las tareas corren siempre; en un equipo
embebido no se destruyen). Los heredados (`drv_adkey`, `ui_input`) conservan su `destroy`.

---------------------------------------------------------------------------------------------------

## 6. LO QUE FALTA / AJUSTES PENDIENTES

- **Sintonizar el control PI** (`PID_KP`, `PID_KI` en `svc_roast_manager.c`). Los valores son un punto de
  partida conservador; hay que ajustarlos con pruebas reales (con poca carga primero).
- **Perfiles de tueste** (`svc_roast_profiles.c`): son valores de ejemplo; calibrarlos con el equipo.
- **Sensor de giro del tambor:** el codigo ya esta listo (menuconfig -> Tambor -> Sensor de giro), pero **no esta instalado**: hoy solo se sabe que se *ordeno* girar. Falta un iman + sensor Hall/reed en GPIO35 (con 10 kohm a 3V3).
- **Verificar el motor TY-50B:** sentido de giro al arrancar, par con el tambor cargado y temperatura del motor tras varios tuestes.
- **Segundo RTC / zona horaria:** la hora del RTC es la hora local que le pongas; no hay zonas horarias.
- **Segundo nivel de proteccion en hardware:** fusible termico (ver seccion 1).
