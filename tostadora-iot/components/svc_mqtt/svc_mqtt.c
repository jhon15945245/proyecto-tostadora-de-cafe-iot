#include <stdio.h>
#include <string.h>
#include <time.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "freertos/event_groups.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_event.h"
#include "esp_netif.h"
#include "esp_netif_sntp.h"
#include "esp_wifi.h"
#include "mqtt_client.h"

#include "net_config.h"
#include "svc_clock.h"
#include "svc_store.h"
#include "svc_outbox.h"
#include "svc_mqtt.h"

static const char *TAG = "svc_mqtt";

#define B_WIFI_UP    BIT0
#define B_MQTT_UP    BIT1
#define B_MQTT_DOWN  BIT2

#define BACKOFF_MAX_S      30
#define CONNECT_WAIT_MS    15000
#define ACK_TIMEOUT_MS     3000
#define FORWARD_GAP_MS     20        /* tasa limitada: pausa entre mensajes del reenvio */
#define RTC_CHECK_PERIOD_MS 10000

static EventGroupHandle_t       s_eg;
static esp_mqtt_client_handle_t s_client;
static QueueHandle_t            s_ack_q;
static esp_timer_handle_t       s_wifi_timer;
static int                      s_wifi_attempt;
static volatile bool            s_sntp_synced;
static bool                     s_sntp_started;

/* ======================= WiFi ======================= */

static void wifi_retry_cb(void *arg)
{
    esp_wifi_connect();
}

static void net_event_handler(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(s_eg, B_WIFI_UP);
        xEventGroupSetBits(s_eg, B_MQTT_DOWN);          /* avisa al supervisor */
        uint32_t wait_s = 1u << (s_wifi_attempt < 5 ? s_wifi_attempt : 5);
        if (wait_s > BACKOFF_MAX_S) {
            wait_s = BACKOFF_MAX_S;
        }
        s_wifi_attempt++;
        ESP_LOGW(TAG, "WIFI_EVENT_STA_DISCONNECTED: reintento en %lu s", (unsigned long)wait_s);
        esp_timer_start_once(s_wifi_timer, (uint64_t)wait_s * 1000000ULL);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        s_wifi_attempt = 0;
        xEventGroupSetBits(s_eg, B_WIFI_UP);
        ESP_LOGI(TAG, "WiFi conectado con IP");
    }
}

static esp_err_t wifi_start(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    const esp_err_t ev = esp_event_loop_create_default();
    if (ev != ESP_OK && ev != ESP_ERR_INVALID_STATE) {
        return ev;
    }
    esp_netif_create_default_wifi_sta();

    const esp_timer_create_args_t targs = { .callback = wifi_retry_cb, .name = "wifi_retry" };
    ESP_ERROR_CHECK(esp_timer_create(&targs, &s_wifi_timer));

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, net_event_handler, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, net_event_handler, NULL));

    wifi_config_t wc = { 0 };
    strlcpy((char *)wc.sta.ssid, NET_WIFI_SSID, sizeof(wc.sta.ssid));
    strlcpy((char *)wc.sta.password, NET_WIFI_PASS, sizeof(wc.sta.password));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_LOGI(TAG, "Conectando a la red WiFi '%s'...", NET_WIFI_SSID);
    return ESP_OK;
}

/* ======================= SNTP -> RTC ======================= */

static void sntp_sync_cb(struct timeval *tv)
{
    s_sntp_synced = true;       /* solo una bandera: el RTC se ajusta desde el supervisor */
}

static void sntp_begin(void)
{
    if (s_sntp_started) {
        return;
    }
    esp_sntp_config_t sc = ESP_NETIF_SNTP_DEFAULT_CONFIG(NET_NTP_SERVER);
    sc.sync_cb = sntp_sync_cb;
    if (esp_netif_sntp_init(&sc) == ESP_OK) {
        s_sntp_started = true;
        ESP_LOGI(TAG, "SNTP iniciado (%s)", NET_NTP_SERVER);
    }
}

static void rtc_follow_sntp(void)
{
    if (!s_sntp_synced) {
        return;
    }
    const time_t now = time(NULL);
    if (now < 1700000000) {
        return;
    }
    const uint32_t rtc = svc_clock_epoch();
    const int64_t diff = (int64_t)now - (int64_t)rtc;
    if (rtc == 0 || diff >= 2 || diff <= -2) {
        if (svc_clock_set_epoch((uint32_t)now) == ESP_OK) {
            ESP_LOGI(TAG, "SNTP ajusto el RTC: antes=%lu, ahora=%lu (desfase %lld s)",
                     (unsigned long)rtc, (unsigned long)now, (long long)diff);
        }
    }
}

/* ======================= MQTT ======================= */

static void mqtt_event_handler(void *args, esp_event_base_t base, int32_t event_id, void *event_data)
{
    esp_mqtt_event_handle_t ev = (esp_mqtt_event_handle_t)event_data;
    switch ((esp_mqtt_event_id_t)event_id) {
    case MQTT_EVENT_CONNECTED:
        xEventGroupClearBits(s_eg, B_MQTT_DOWN);
        xEventGroupSetBits(s_eg, B_MQTT_UP);
        ESP_LOGI(TAG, "MQTT conectado");
        esp_mqtt_client_publish(s_client, NET_TOPIC_STATE, "online", 0, 1, 1);
        break;
    case MQTT_EVENT_DISCONNECTED:
        xEventGroupClearBits(s_eg, B_MQTT_UP);
        xEventGroupSetBits(s_eg, B_MQTT_DOWN);
        ESP_LOGW(TAG, "MQTT_EVENT_DISCONNECTED");
        break;
    case MQTT_EVENT_PUBLISHED: {
        const int id = ev->msg_id;
        xQueueSend(s_ack_q, &id, 0);        /* PUBACK recibido */
        break;
    }
    case MQTT_EVENT_ERROR:
        ESP_LOGW(TAG, "MQTT_EVENT_ERROR (broker no alcanzable o rechazo de credenciales)");
        break;
    default:
        break;
    }
}

static esp_err_t mqtt_setup(void)
{
    esp_mqtt_client_config_t cfg = { 0 };
    cfg.broker.address.uri = NET_MQTT_URI;
    cfg.credentials.username = NET_MQTT_USER;
    cfg.credentials.client_id = NET_DEVICE_ID;
    cfg.credentials.authentication.password = NET_MQTT_PASS;
    cfg.session.keepalive = NET_MQTT_KEEPALIVE_S;
    cfg.session.last_will.topic = NET_TOPIC_STATE;     /* LWT: el broker publica "offline" si el nodo cae */
    cfg.session.last_will.msg = "offline";
    cfg.session.last_will.msg_len = 7;
    cfg.session.last_will.qos = 1;
    cfg.session.last_will.retain = 1;
    cfg.network.disable_auto_reconnect = true;          /* la reconexion con backoff la hace el supervisor */

    s_client = esp_mqtt_client_init(&cfg);
    if (!s_client) {
        return ESP_FAIL;
    }
    return esp_mqtt_client_register_event(s_client, ESP_EVENT_ANY_ID, mqtt_event_handler, NULL);
}

/* Supervisor: arranca MQTT cuando hay WiFi, y si se cae lo reinicia con espera creciente (1,2,4..30 s). */
static void supervisor_task(void *arg)
{
    int backoff_s = 1;
    while (1) {
        xEventGroupWaitBits(s_eg, B_WIFI_UP, pdFALSE, pdTRUE, portMAX_DELAY);
        sntp_begin();

        xEventGroupClearBits(s_eg, B_MQTT_DOWN);
        esp_mqtt_client_start(s_client);
        const EventBits_t b = xEventGroupWaitBits(s_eg, B_MQTT_UP | B_MQTT_DOWN, pdFALSE, pdFALSE,
                                                  pdMS_TO_TICKS(CONNECT_WAIT_MS));
        if (b & B_MQTT_UP) {
            backoff_s = 1;
            while (!(xEventGroupWaitBits(s_eg, B_MQTT_DOWN, pdFALSE, pdFALSE,
                                         pdMS_TO_TICKS(RTC_CHECK_PERIOD_MS)) & B_MQTT_DOWN)) {
                rtc_follow_sntp();
            }
        }
        esp_mqtt_client_stop(s_client);
        xEventGroupClearBits(s_eg, B_MQTT_UP);
        ESP_LOGW(TAG, "sin conexion MQTT: nuevo intento en %d s", backoff_s);
        vTaskDelay(pdMS_TO_TICKS(backoff_s * 1000));
        if (!(b & B_MQTT_UP) && backoff_s < BACKOFF_MAX_S) {
            backoff_s = (backoff_s * 2 > BACKOFF_MAX_S) ? BACKOFF_MAX_S : backoff_s * 2;
        }
        rtc_follow_sntp();
    }
}

/* ======================= Reenviador (SD -> MQTT) ======================= */

static bool wait_puback(int msg_id)
{
    const TickType_t end = xTaskGetTickCount() + pdMS_TO_TICKS(ACK_TIMEOUT_MS);
    for (;;) {
        const int32_t left = (int32_t)(end - xTaskGetTickCount());
        if (left <= 0) {
            return false;
        }
        int got;
        if (xQueueReceive(s_ack_q, &got, (TickType_t)left) == pdTRUE && got == msg_id) {
            return true;
        }
    }
}

static void forwarder_task(void *arg)
{
    outbox_cursor_t cur = { 0 };
    uint32_t acked = svc_store_acked_seq();
    bool dirty = false;
    char json[256];

    while (1) {
        if (!(xEventGroupGetBits(s_eg) & B_MQTT_UP)) {
            vTaskDelay(pdMS_TO_TICKS(500));
            continue;
        }

        if (!cur.valid) {
            bool ok = false;
            if (svc_store_sd_lock(500)) {
                ok = outbox_locate(STORE_MOUNT_POINT, acked, &cur);
                svc_store_sd_unlock();
            }
            if (!ok) {
                svc_store_wait_row(1000);
                continue;
            }
            ESP_LOGI(TAG, "reenvio: se continua despues del seq %lu (%s)", (unsigned long)acked, cur.path);
        }

        outbox_row_t row;
        outbox_cursor_t next;
        outbox_result_t res = OB_ERROR;
        if (svc_store_sd_lock(500)) {
            res = outbox_peek(STORE_MOUNT_POINT, &cur, &row, &next);
            svc_store_sd_unlock();
        }

        if (res == OB_NONE) {
            if (dirty) {
                svc_store_set_acked_seq(acked, true);
                dirty = false;
            }
            svc_store_wait_row(1000);
            continue;
        }
        if (res == OB_ERROR) {
            cur.valid = false;                  /* SD retirada o en uso: volver a ubicarse */
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        if (res == OB_SKIP) {
            cur = next;
            continue;
        }

        /* OB_ROW */
        if (row.seq <= acked) {                 /* ya confirmada antes (reinicio o fila repetida) */
            cur = next;
            continue;
        }
        if (row.ts == 0) {
            ESP_LOGW(TAG, "seq %lu sin hora valida (RTC): queda solo en la SD", (unsigned long)row.seq);
            acked = row.seq;
            svc_store_set_acked_seq(acked, false);
            dirty = true;
            cur = next;
            continue;
        }
        if (outbox_format_json(&row, NET_DEVICE_ID, json, sizeof(json)) < 0) {
            cur = next;
            continue;
        }

        xQueueReset(s_ack_q);
        const int msg_id = esp_mqtt_client_publish(s_client, NET_TOPIC_DATA, json, 0, 1, 0);
        if (msg_id < 0) {
            vTaskDelay(pdMS_TO_TICKS(500));
            continue;
        }
        if (wait_puback(msg_id)) {              /* solo con PUBACK se da por enviada */
            acked = row.seq;
            svc_store_set_acked_seq(acked, false);
            dirty = true;
            cur = next;
            vTaskDelay(pdMS_TO_TICKS(FORWARD_GAP_MS));
        } else {
            ESP_LOGW(TAG, "sin PUBACK del seq %lu: se reintenta", (unsigned long)row.seq);
        }
    }
}

/* ======================= Inicio ======================= */

esp_err_t svc_mqtt_create(void)
{
    s_eg = xEventGroupCreate();
    s_ack_q = xQueueCreate(8, sizeof(int));
    if (!s_eg || !s_ack_q) {
        return ESP_ERR_NO_MEM;
    }
    esp_err_t err = mqtt_setup();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "no se pudo crear el cliente MQTT");
        return err;
    }
    err = wifi_start();
    if (err != ESP_OK) {
        return err;
    }
    if (xTaskCreate(supervisor_task, "net_sup", 5120, NULL, 3, NULL) != pdPASS ||
        xTaskCreate(forwarder_task, "net_fwd", 8192, NULL, 2, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    ESP_LOGI(TAG, "Red lista: nodo %s -> %s", NET_DEVICE_ID, NET_MQTT_URI);
    return ESP_OK;
}
