#pragma once
/* Lectura de la "bandeja de salida" (los CSV de la microSD) y armado de la trama JSON.
 * Codigo puro de C estandar (stdio/dirent): se prueba en el PC sin hardware.
 *
 * Archivos: S<seq_inicial 7 digitos>.CSV (nombre 8.3). Ordenar por nombre = ordenar por seq.
 * Fila: seq,ts,t_s,temp_c,objetivo_c,calor_pct,estado,proximidad,ventilador_rpm,perfil */
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

typedef struct {
    uint32_t seq, ts, t_s;
    float    temp_c, setpoint_c;
    unsigned heat_pct, estado, prox, fan_rpm;
    char     perfil[17];
} outbox_row_t;

typedef struct {
    char path[64];
    long offset;      /* posicion del inicio de la siguiente linea por leer */
    bool valid;
} outbox_cursor_t;

typedef enum {
    OB_ROW,    /* hay una fila valida en 'row'; 'next' es el cursor tras ella */
    OB_SKIP,   /* se avanza sin fila (encabezado, linea danada o cambio de archivo) */
    OB_NONE,   /* nada nuevo por ahora */
    OB_ERROR   /* no se pudo leer (p. ej. SD retirada): hay que volver a ubicarse */
} outbox_result_t;

bool outbox_file_seq(const char *name, uint32_t *first_seq);
bool outbox_parse_line(const char *line, outbox_row_t *r);
int  outbox_format_json(const outbox_row_t *r, const char *device_id, char *out, size_t n);

/* Ubica el cursor en la primera fila con seq > acked. */
bool outbox_locate(const char *dir, uint32_t acked, outbox_cursor_t *c);
outbox_result_t outbox_peek(const char *dir, const outbox_cursor_t *c,
                            outbox_row_t *row, outbox_cursor_t *next);
