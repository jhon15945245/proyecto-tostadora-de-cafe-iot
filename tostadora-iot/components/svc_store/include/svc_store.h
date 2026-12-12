#pragma once
/* Estado persistente del nodo (NVS) y candado compartido de la microSD.
 *  - seq_next : siguiente numero de secuencia a asignar (se guarda en cada fila)
 *  - seq_ack  : ultimo seq confirmado por el broker con PUBACK (se guarda por lotes) */
#include <stdint.h>
#include <stdbool.h>
#include "esp_err.h"

#define STORE_MOUNT_POINT "/sdcard"

esp_err_t svc_store_init(void);   /* requiere nvs_flash_init() hecho */

uint32_t svc_store_peek_next_seq(void);
uint32_t svc_store_take_next_seq(void);      /* asigna y guarda en NVS */

uint32_t svc_store_acked_seq(void);
void     svc_store_set_acked_seq(uint32_t seq, bool persist_now);

/* Candado: el logger escribe y el reenviador lee; nunca a la vez. */
bool svc_store_sd_lock(uint32_t timeout_ms);
void svc_store_sd_unlock(void);

/* Aviso "hay una fila nueva en la SD" (logger -> reenviador). */
void svc_store_row_signal(void);
bool svc_store_wait_row(uint32_t timeout_ms);
