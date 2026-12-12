#pragma once
/* Configuracion de red del nodo. EDITA ESTE ARCHIVO con tus datos y NO lo subas a un repositorio
 * con claves reales (agregalo a .gitignore). */

#define NET_WIFI_SSID        "Tugo"                       /* la MISMA red en la que esta la Raspberry */
#define NET_WIFI_PASS        "11223344"

#define NET_MQTT_URI         "mqtt://10.39.132.4"          /* IP de la Raspberry (broker Mosquitto) */
#define NET_MQTT_USER        "esp32"
#define NET_MQTT_PASS        "jhon159"         /* la que pusiste para 'esp32' en instalar.sh */

#define NET_DEVICE_ID        "tostadora-01"               /* debe coincidir con el topic y con la trama */
#define NET_TOPIC_DATA       "tostadora/" NET_DEVICE_ID "/datos"
#define NET_TOPIC_STATE      "tostadora/" NET_DEVICE_ID "/estado"

#define NET_NTP_SERVER       "pool.ntp.org"               /* SNTP ajusta el RTC cuando hay internet */
#define NET_MQTT_KEEPALIVE_S 30
