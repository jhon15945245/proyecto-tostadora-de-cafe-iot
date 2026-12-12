#pragma once
#include "esp_err.h"

/* Arranca WiFi (reintento con espera creciente), SNTP (ajusta el RTC), cliente MQTT
 * (QoS 1, LWT, keepalive, reconexion con backoff) y el reenviador que publica desde la SD.
 * Requiere: nvs_flash_init(), svc_store_init() y svc_clock_init() ya hechos. */
esp_err_t svc_mqtt_create(void);
