#pragma once

/* Logica PURA del sensor de giro del tambor (sin hardware): se prueba en el PC con
 * host_tests/correr_pruebas.sh. La usa drv_drum_ac.c. */

#include <stdbool.h>
#include <stdint.h>

/* rpm del eje a partir del tiempo entre dos pulsos. 0 si el dato no sirve. */
uint32_t drum_rpm_from_period_us(uint32_t period_us, unsigned ppr);

/* true si el periodo corresponde a una velocidad creible (entre min_rpm y max_rpm). */
bool drum_period_ok(uint32_t period_us, unsigned ppr, unsigned min_rpm, unsigned max_rpm);

/* Separacion minima entre pulsos validos (anti-rebote / anti-ruido): la mitad del
 * periodo a la velocidad maxima creible. */
uint32_t drum_min_gap_us(unsigned ppr, unsigned max_rpm);

/* Tiempo sin pulsos tras el cual se considera que el tambor se detuvo: 1,5 veces el
 * periodo a la velocidad minima. */
uint32_t drum_stale_us(unsigned ppr, unsigned min_rpm);

/* true si el ultimo pulso es reciente (soporta el desborde del contador de 32 bits). */
bool drum_fresh(uint32_t now_us, uint32_t last_pulse_us, uint32_t stale_us);
