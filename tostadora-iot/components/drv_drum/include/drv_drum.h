#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

typedef struct drv_drum_s *drv_drum_handle_t;

esp_err_t drv_drum_create(drv_drum_handle_t *out_handle);

void drv_drum_set(drv_drum_handle_t h, bool on);

/* Se ORDENO girar. */
bool drv_drum_commanded(drv_drum_handle_t h);

/* Hay potencia en el motor (L298N) o el rele esta cerrado (motor AC). */
bool drv_drum_running(drv_drum_handle_t h);

/* El giro se da por bueno. L298N: igual que running. Motor AC sin sensor: paso el tiempo de
 * arranque desde la orden. Motor AC con sensor: llegan pulsos a una velocidad creible. */
bool drv_drum_spinning(drv_drum_handle_t h);

/* rpm medidas por el sensor. 0 si no hay sensor o no hay giro verificado. */
uint32_t drv_drum_rpm(drv_drum_handle_t h);

uint8_t drv_drum_power(drv_drum_handle_t h);

uint32_t drv_drum_cycles(drv_drum_handle_t h);
