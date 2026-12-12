/* Registro en microSD con identidad por fila (seq + ts UTC), rotacion de archivos,
 * reintento de montaje sin reiniciar y retencion en RAM mientras la SD no esta disponible.
 *
 * Cada fila: seq,ts,t_s,temp_c,objetivo_c,calor_pct,estado,proximidad,ventilador_rpm,perfil
 *  - seq : monotonico y persistente (NVS), lo asigna este modulo al recibir la fila
 *  - ts  : epoch UTC tomado por el gestor de tueste en el instante de la muestra
 * Archivos: S<seq_inicial>.CSV (8.3). Se abre uno nuevo en cada tueste y al superar ROTATE_BYTES. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <inttypes.h>
#include <unistd.h>
#include <dirent.h>
#include <sys/stat.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/spi_common.h"
#include "driver/sdspi_host.h"
#include "esp_vfs_fat.h"
#include "sdmmc_cmd.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_timer.h"

#include "board_pins.h"
#include "roast_types.h"
#include "svc_store.h"
#include "svc_logger.h"

static const char *TAG = "svc_logger";

#define LOGGER_TASK_STACK   6144
#define LOGGER_TASK_PRIO    2
#define LOGGER_TASK_CORE    0
#define SD_HOST_ID          SPI3_HOST
#define MOUNT_POINT         STORE_MOUNT_POINT

#define CSV_HEADER "seq,ts,t_s,temp_c,objetivo_c,calor_pct,estado,proximidad,ventilador_rpm,perfil"

#define RING_CAP            512                 /* filas retenidas en RAM si la SD falla (~8 min a 1 Hz) */
#define ROTATE_BYTES        (128u * 1024u)
#define REMOUNT_PERIOD_MS   3000
#define IDLE_FLUSH_MS       2000
#define STATS_EVERY         30

struct svc_logger_s {
    svc_logger_config_t c;
    sdmmc_card_t       *card;
    bool                bus_ready;
    bool                mounted;
    FILE               *file;
    char                last_path[40];
    size_t              file_bytes;
    log_entry_t        *ring;
    uint16_t            head;
    uint16_t            count;
    uint32_t            dropped;
    TickType_t          last_mount_try;
    uint32_t            wr_n;
    int64_t             wr_sum_us;
    int64_t             wr_max_us;
};

/* ---------- montaje ---------- */

static bool sd_mount(struct svc_logger_s *h)
{
    if (h->mounted) {
        return true;
    }

    if (!h->bus_ready) {
        const spi_bus_config_t bus_cfg = {
            .mosi_io_num     = PIN_SD_MOSI,
            .miso_io_num     = PIN_SD_MISO,
            .sclk_io_num     = PIN_SD_SCLK,
            .quadwp_io_num   = -1,
            .quadhd_io_num   = -1,
            .max_transfer_sz = 4000,
        };
        const esp_err_t ret = spi_bus_initialize(SD_HOST_ID, &bus_cfg, SDSPI_DEFAULT_DMA);
        if (ret != ESP_OK) {
            ESP_LOGE(TAG, "no se pudo iniciar el bus SPI de la SD (%s)", esp_err_to_name(ret));
            return false;
        }
        h->bus_ready = true;
    }

    const esp_vfs_fat_sdmmc_mount_config_t mount_cfg = {
        .format_if_mount_failed = false,
        .max_files              = 3,
        .allocation_unit_size   = 16 * 1024,
    };
    sdmmc_host_t host = SDSPI_HOST_DEFAULT();
    host.slot = SD_HOST_ID;
    host.max_freq_khz = 4000;

    sdspi_device_config_t slot_cfg = SDSPI_DEVICE_CONFIG_DEFAULT();
    slot_cfg.gpio_cs  = PIN_SD_CS;
    slot_cfg.host_id  = SD_HOST_ID;

    const esp_err_t ret = esp_vfs_fat_sdspi_mount(MOUNT_POINT, &host, &slot_cfg, &mount_cfg, &h->card);
    if (ret != ESP_OK) {
        ESP_LOGW(TAG, "no se pudo montar la microSD (%s). Las filas se retienen en RAM y se reintenta.",
                 esp_err_to_name(ret));
        return false;
    }
    h->mounted = true;
    xEventGroupSetBits(h->c.events, EVT_SD_OK);
    ESP_LOGI(TAG, "microSD montada");
    return true;
}

static bool try_mount(struct svc_logger_s *h)
{
    if (sd_mount(h)) {
        return true;
    }
    h->last_mount_try = xTaskGetTickCount();
    return false;
}

/* Cierra todo y desmonta, para poder volver a montar sin reiniciar. */
static void sd_drop(struct svc_logger_s *h)
{
    if (h->file) {
        fclose(h->file);
        h->file = NULL;
    }
    if (h->mounted) {
        esp_vfs_fat_sdcard_unmount(MOUNT_POINT, h->card);
        h->mounted = false;
        h->card = NULL;
    }
    xEventGroupClearBits(h->c.events, EVT_SD_OK);
    h->last_mount_try = xTaskGetTickCount();
    ESP_LOGW(TAG, "microSD no disponible (retirada o con error): se desmonta y se reintenta");
}

static void close_file(struct svc_logger_s *h)
{
    if (h->file) {
        fclose(h->file);
        h->file = NULL;
        ESP_LOGI(TAG, "archivo cerrado");
    }
}

/* ---------- archivo y escritura ---------- */

static bool open_new_file(struct svc_logger_s *h, uint32_t first_seq)
{
    char path[40];
    snprintf(path, sizeof(path), MOUNT_POINT "/S%07lu.CSV", (unsigned long)first_seq);

    h->file = fopen(path, "a");     /* "a": nunca borra datos si el nombre ya existia */
    if (!h->file) {
        ESP_LOGE(TAG, "no se pudo abrir %s", path);
        return false;
    }
    fseek(h->file, 0, SEEK_END);
    long pos = ftell(h->file);
    if (pos <= 0) {
        if (fprintf(h->file, "%s\n", CSV_HEADER) < 0 || fflush(h->file) != 0 || fsync(fileno(h->file)) != 0) {
            fclose(h->file);
            h->file = NULL;
            return false;
        }
        pos = (long)strlen(CSV_HEADER) + 1;
        printf("CSV,%s\n", CSV_HEADER);
    }
    h->file_bytes = (size_t)pos;
    strlcpy(h->last_path, path, sizeof(h->last_path));
    ESP_LOGI(TAG, "registrando en %s", path);
    return true;
}

static int format_row(const log_entry_t *e, char *buf, size_t n)
{
    return snprintf(buf, n, "%lu,%lu,%lu,%.1f,%.1f,%u,%u,%u,%u,%s",
                    (unsigned long)e->seq, (unsigned long)e->ts, (unsigned long)e->t_s,
                    (double)e->temp_c, (double)e->setpoint_c,
                    (unsigned)e->heat_pct, (unsigned)e->state, (unsigned)e->prox,
                    (unsigned)e->fan_rpm, e->profile);
}

static bool write_row(struct svc_logger_s *h, const log_entry_t *e)
{
    char row[160];
    const int len = format_row(e, row, sizeof(row) - 1);
    row[len] = '\n';
    row[len + 1] = '\0';

    const int64_t t0 = esp_timer_get_time();
    const bool ok = fputs(row, h->file) >= 0 && fflush(h->file) == 0 && fsync(fileno(h->file)) == 0;
    const int64_t dt = esp_timer_get_time() - t0;
    if (!ok) {
        return false;
    }
    h->file_bytes += (size_t)len + 1;

    h->wr_n++;
    h->wr_sum_us += dt;
    if (dt > h->wr_max_us) {
        h->wr_max_us = dt;
    }
    if (h->wr_n % STATS_EVERY == 0) {
        ESP_LOGI(TAG, "SD: escritura+fsync prom=%" PRId64 " us, max=%" PRId64 " us (ultimas %d filas)",
                 h->wr_sum_us / STATS_EVERY, h->wr_max_us, STATS_EVERY);
        h->wr_sum_us = 0;
        h->wr_max_us = 0;
    }
    return true;
}

/* ---------- cola de retencion en RAM ---------- */

static void ring_push(struct svc_logger_s *h, const log_entry_t *e)
{
    if (h->count == RING_CAP) {
        h->head = (uint16_t)((h->head + 1) % RING_CAP);
        h->count--;
        h->dropped++;
        ESP_LOGE(TAG, "RAM llena con la SD caida: se descarta la fila mas antigua (total %lu)",
                 (unsigned long)h->dropped);
    }
    h->ring[(h->head + h->count) % RING_CAP] = *e;
    h->count++;
}

/* Escribe en la SD todo lo pendiente. Si la SD falla, las filas se quedan en RAM. */
static void flush_pending(struct svc_logger_s *h)
{
    if (h->count == 0) {
        return;
    }
    if (!svc_store_sd_lock(1000)) {
        return;
    }
    if (!h->mounted) {
        if ((xTaskGetTickCount() - h->last_mount_try) < pdMS_TO_TICKS(REMOUNT_PERIOD_MS) || !try_mount(h)) {
            svc_store_sd_unlock();
            return;
        }
        ESP_LOGI(TAG, "microSD recuperada: se vuelcan %u filas retenidas", (unsigned)h->count);
    }

    bool wrote = false;
    while (h->count > 0) {
        const log_entry_t *e = &h->ring[h->head];
        if (h->file && h->file_bytes >= ROTATE_BYTES) {
            close_file(h);                      /* rotacion por tamano */
        }
        if (!h->file && !open_new_file(h, e->seq)) {
            sd_drop(h);
            break;
        }
        if (!write_row(h, e)) {
            ESP_LOGE(TAG, "error de escritura en la SD");
            sd_drop(h);
            break;
        }
        h->head = (uint16_t)((h->head + 1) % RING_CAP);
        h->count--;
        wrote = true;
    }
    svc_store_sd_unlock();

    if (wrote) {
        svc_store_row_signal();
    }
}

/* ---------- volcado por consola ---------- */

static void dump_sd(struct svc_logger_s *h)
{
    if (!svc_store_sd_lock(3000)) {
        printf("DUMP,la microSD esta ocupada\n");
        return;
    }
    if (h->file) {
        printf("DUMP,hay un tueste en curso: detenlo primero (OK largo) y vuelve a pedir el volcado\n");
        svc_store_sd_unlock();
        return;
    }
    if (!try_mount(h)) {
        printf("DUMP,la microSD no esta disponible\n");
        svc_store_sd_unlock();
        return;
    }

    DIR *dir = opendir(MOUNT_POINT);
    if (!dir) {
        printf("DUMP,no se pudo abrir la tarjeta\n");
        svc_store_sd_unlock();
        return;
    }
    char best[40] = "";
    int count = 0;
    printf("DUMP,archivos en la SD:\n");
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        char path[300];
        struct stat st;
        snprintf(path, sizeof(path), MOUNT_POINT "/%s", de->d_name);
        const long size = (stat(path, &st) == 0) ? (long)st.st_size : -1L;
        printf("DUMP,  %s  (%ld bytes)\n", de->d_name, size);
        count++;
        const size_t n = strlen(de->d_name);
        if (n > 4 && strcasecmp(&de->d_name[n - 4], ".csv") == 0 && strcmp(path, best) > 0) {
            strlcpy(best, path, sizeof(best));
        }
    }
    closedir(dir);
    printf("DUMP,%d archivo(s)\n", count);

    const char *target = h->last_path[0] ? h->last_path : best;
    if (!target[0]) {
        printf("DUMP,no hay ningun .CSV en la tarjeta\n");
        svc_store_sd_unlock();
        return;
    }
    FILE *f = fopen(target, "r");
    if (!f) {
        printf("DUMP,no se pudo abrir %s\n", target);
        svc_store_sd_unlock();
        return;
    }
    printf("===== INICIO %s =====\n", target);
    char buf[160];
    int lines = 0;
    while (fgets(buf, sizeof(buf), f) && lines < 3000) {
        fputs(buf, stdout);
        lines++;
    }
    fclose(f);
    printf("===== FIN (%d lineas) =====\n", lines);
    svc_store_sd_unlock();
}

/* ---------- tarea ---------- */

static void logger_task(void *arg)
{
    struct svc_logger_s *h = (struct svc_logger_s *)arg;

    if (svc_store_sd_lock(10000)) {
        try_mount(h);
        svc_store_sd_unlock();
    }

    while (1) {
        log_entry_t e;
        if (xQueueReceive(h->c.log_queue, &e, pdMS_TO_TICKS(IDLE_FLUSH_MS)) != pdTRUE) {
            flush_pending(h);           /* tambien reintenta la SD cuando no llegan filas */
            continue;
        }
        switch (e.evt) {
        case LOG_EVT_START:
            flush_pending(h);
            if (svc_store_sd_lock(5000)) {
                close_file(h);          /* el siguiente tueste abre un archivo nuevo */
                if (!h->mounted) {
                    try_mount(h);
                }
                svc_store_sd_unlock();
            }
            break;

        case LOG_EVT_ROW: {
            e.seq = svc_store_take_next_seq();
            char row[160];
            format_row(&e, row, sizeof(row));
            printf("CSV,%s\n", row);
            ring_push(h, &e);
            flush_pending(h);
            break;
        }

        case LOG_EVT_END:
            flush_pending(h);
            if (svc_store_sd_lock(5000)) {
                close_file(h);
                svc_store_sd_unlock();
            }
            break;

        case LOG_EVT_DUMP:
            dump_sd(h);
            break;
        }
    }
}

esp_err_t svc_logger_create(const svc_logger_config_t *cfg, svc_logger_handle_t *out_handle)
{
    ESP_RETURN_ON_FALSE(cfg && cfg->log_queue && cfg->events && out_handle,
                        ESP_ERR_INVALID_ARG, TAG, "argumento nulo");
    *out_handle = NULL;

    struct svc_logger_s *h = calloc(1, sizeof(struct svc_logger_s));
    ESP_RETURN_ON_FALSE(h, ESP_ERR_NO_MEM, TAG, "sin memoria");
    h->c = *cfg;
    h->ring = calloc(RING_CAP, sizeof(log_entry_t));
    if (!h->ring) {
        free(h);
        return ESP_ERR_NO_MEM;
    }

    const BaseType_t ok = xTaskCreatePinnedToCore(logger_task, "logger", LOGGER_TASK_STACK, h,
                                                  LOGGER_TASK_PRIO, NULL, LOGGER_TASK_CORE);
    if (ok != pdPASS) {
        free(h->ring);
        free(h);
        ESP_LOGE(TAG, "no se pudo crear la tarea");
        return ESP_ERR_NO_MEM;
    }
    ESP_LOGI(TAG, "Registro en SD listo (seq + ts UTC, rotacion, reintento de SD)");
    *out_handle = h;
    return ESP_OK;
}
