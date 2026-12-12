#pragma once
/* Reloj del sistema basado en el RTC DS3231. El RTC guarda SIEMPRE hora UTC. */
#include <stdint.h>
#include "esp_err.h"
#include "drv_ds3231.h"
#include "clock_math.h"

void svc_clock_init(drv_ds3231_handle_t rtc);

/* Epoch UTC en segundos leido del RTC. Devuelve 0 si no hay hora valida
 * (sin RTC, error de bus, flag de oscilador OSF activo o anio < 2024). */
uint32_t svc_clock_epoch(void);

/* Ajusta el RTC con un epoch UTC (lo usa SNTP). */
esp_err_t svc_clock_set_epoch(uint32_t epoch);
