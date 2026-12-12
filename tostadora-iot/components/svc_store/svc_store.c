#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "nvs.h"
#include "esp_log.h"
#include "svc_store.h"

static const char *TAG = "svc_store";
#define NVS_NS        "nodo"
#define KEY_SEQ_NEXT  "seq_next"
#define KEY_SEQ_ACK   "seq_ack"
#define ACK_PERSIST_EVERY 20

static nvs_handle_t      s_nvs;
static SemaphoreHandle_t s_sd_mutex;
static SemaphoreHandle_t s_row_sem;
static uint32_t s_next = 1;
static uint32_t s_acked = 0;
static uint32_t s_acked_persisted = 0;
static unsigned s_ack_pending = 0;

esp_err_t svc_store_init(void)
{
    s_sd_mutex = xSemaphoreCreateMutex();
    s_row_sem  = xSemaphoreCreateBinary();
    if (!s_sd_mutex || !s_row_sem) {
        return ESP_ERR_NO_MEM;
    }
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &s_nvs);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "no se pudo abrir NVS (%s)", esp_err_to_name(err));
        return err;
    }
    uint32_t v;
    if (nvs_get_u32(s_nvs, KEY_SEQ_NEXT, &v) == ESP_OK && v >= 1) {
        s_next = v;
    }
    if (nvs_get_u32(s_nvs, KEY_SEQ_ACK, &v) == ESP_OK) {
        s_acked = v;
        s_acked_persisted = v;
    }
    ESP_LOGI(TAG, "seq siguiente=%lu, ultimo confirmado=%lu", (unsigned long)s_next, (unsigned long)s_acked);
    return ESP_OK;
}

uint32_t svc_store_peek_next_seq(void)
{
    return s_next;
}

uint32_t svc_store_take_next_seq(void)
{
    const uint32_t seq = s_next++;
    if (nvs_set_u32(s_nvs, KEY_SEQ_NEXT, s_next) != ESP_OK || nvs_commit(s_nvs) != ESP_OK) {
        ESP_LOGE(TAG, "no se pudo guardar seq_next en NVS");
    }
    return seq;
}

uint32_t svc_store_acked_seq(void)
{
    return s_acked;
}

void svc_store_set_acked_seq(uint32_t seq, bool persist_now)
{
    if (seq > s_acked) {
        s_acked = seq;
        s_ack_pending++;
    }
    if (s_acked != s_acked_persisted && (persist_now || s_ack_pending >= ACK_PERSIST_EVERY)) {
        if (nvs_set_u32(s_nvs, KEY_SEQ_ACK, s_acked) == ESP_OK && nvs_commit(s_nvs) == ESP_OK) {
            s_acked_persisted = s_acked;
            s_ack_pending = 0;
        } else {
            ESP_LOGE(TAG, "no se pudo guardar seq_ack en NVS");
        }
    }
}

bool svc_store_sd_lock(uint32_t timeout_ms)
{
    return xSemaphoreTake(s_sd_mutex, pdMS_TO_TICKS(timeout_ms)) == pdTRUE;
}

void svc_store_sd_unlock(void)
{
    xSemaphoreGive(s_sd_mutex);
}

void svc_store_row_signal(void)
{
    xSemaphoreGive(s_row_sem);
}

bool svc_store_wait_row(uint32_t timeout_ms)
{
    return xSemaphoreTake(s_row_sem, pdMS_TO_TICKS(timeout_ms)) == pdTRUE;
}
