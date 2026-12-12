#include "sdkconfig.h"

#if CONFIG_DRUM_AC

/* Tambor con motor AC sincrono (TY-50B) conmutado por un canal de rele.
 * Velocidad fija: solo hay encendido y apagado (sin PWM, sin pulso de arranque).
 * Con CONFIG_DRUM_SENSE_PULSES un sensor Hall/reed en GPIO35 da 1 pulso por vuelta y
 * drv_drum_spinning() solo dice "gira" si los pulsos llegan a una velocidad creible. */

#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/gpio.h"
#include "esp_attr.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_timer.h"

#include "board_pins.h"
#include "drv_drum.h"
#include "drum_math.h"

static const char *TAG = "drv_drum";

#if CONFIG_DRUM_OUT_AC_RELAY_ACTIVE_LOW
#define DRUM_ACTIVE_LOW  1
#define DRUM_KIND        "rele ACTIVO EN BAJO"
#define DRUM_PIN_MODE    GPIO_MODE_OUTPUT_OD
#else
#define DRUM_ACTIVE_LOW  0
#define DRUM_KIND        "rele ACTIVO EN ALTO"
#define DRUM_PIN_MODE    GPIO_MODE_OUTPUT
#endif
#define DRUM_OFF_LEVEL   (DRUM_ACTIVE_LOW ? 1 : 0)

#define DRUM_SPINUP_TICKS  pdMS_TO_TICKS(CONFIG_DRUM_SPINUP_MS)

#if CONFIG_DRUM_SENSE_PULSES
#define DRUM_SENSE_TXT  "en GPIO35: se comprueba el giro"
#else
#define DRUM_SENSE_TXT  "NO se usa: solo se confia en la orden (MENOS SEGURO)"
#endif

#if CONFIG_DRUM_SENSE_PULSES
#define DRUM_TASK_STACK  2048
#define DRUM_TASK_PRIO   3
#define DRUM_TASK_CORE   1
#define DRUM_LOG_MS      2000
#endif

static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;

struct drv_drum_s {
    bool       commanded;
    TickType_t on_tick;
    uint32_t   on_count;
#if CONFIG_DRUM_SENSE_PULSES
    volatile uint32_t last_pulse_us;
    volatile uint32_t period_us;
    volatile uint32_t pulses;
    volatile bool     have_pulse;
    uint32_t          min_gap_us;
    uint32_t          stale_us;
    uint32_t          last_count;
    int               log_div;
#endif
};

#if CONFIG_DRUM_SENSE_PULSES
static void IRAM_ATTR hall_isr(void *arg)
{
    struct drv_drum_s *h = (struct drv_drum_s *)arg;
    const uint32_t now_us = (uint32_t)esp_timer_get_time();

    portENTER_CRITICAL_ISR(&s_mux);
    if (h->have_pulse) {
        if ((uint32_t)(now_us - h->last_pulse_us) < h->min_gap_us) {
            portEXIT_CRITICAL_ISR(&s_mux);
            return;                      /* rebote o ruido: demasiado pronto para ser otra vuelta */
        }
        h->period_us = (uint32_t)(now_us - h->last_pulse_us);
    }
    h->last_pulse_us = now_us;
    h->have_pulse = true;
    h->pulses++;
    portEXIT_CRITICAL_ISR(&s_mux);
}
#endif

static void drum_pin(bool on)
{
    gpio_set_level(PIN_DRUM_RELAY, (on ? !DRUM_OFF_LEVEL : DRUM_OFF_LEVEL) ? 1 : 0);
}

/* Debe llamarse dentro de la seccion critica. */
static bool ready_locked(struct drv_drum_s *h)
{
    return h->commanded && (int32_t)(xTaskGetTickCount() - (h->on_tick + DRUM_SPINUP_TICKS)) >= 0;
}

#if CONFIG_DRUM_SENSE_PULSES
/* Debe llamarse dentro de la seccion critica. */
static bool pulses_ok_locked(struct drv_drum_s *h)
{
    const uint32_t now_us = (uint32_t)esp_timer_get_time();
    return h->have_pulse &&
           drum_fresh(now_us, h->last_pulse_us, h->stale_us) &&
           drum_period_ok(h->period_us, CONFIG_DRUM_SENSE_PPR, CONFIG_DRUM_MIN_RPM, CONFIG_DRUM_MAX_RPM);
}

static void drum_task(void *arg)
{
    drv_drum_handle_t h = (drv_drum_handle_t)arg;
    TickType_t last = xTaskGetTickCount();

    while (1) {
        vTaskDelayUntil(&last, pdMS_TO_TICKS(DRUM_LOG_MS));

        bool on, ready;
        uint32_t count;
        portENTER_CRITICAL(&s_mux);
        on = h->commanded;
        ready = ready_locked(h);
        count = h->pulses;
        portEXIT_CRITICAL(&s_mux);
        const uint32_t d = count - h->last_count;
        h->last_count = count;

        if (!on) {
            continue;
        }
        if (drv_drum_spinning(h)) {
            if ((++h->log_div % 2) == 0) {
                ESP_LOGI(TAG, "tambor girando: ~%u rpm (%u pulsos en %d s)",
                         (unsigned)drv_drum_rpm(h), (unsigned)d, DRUM_LOG_MS / 1000);
            }
        } else if (ready) {
            ESP_LOGW(TAG, "tambor ORDENADO a girar pero sin giro creible (%u pulsos en %d s). "
                          "Motor trabado, iman/Hall mal puesto, o falta la resistencia de 10 kohm a 3V3 en GPIO%d",
                     (unsigned)d, DRUM_LOG_MS / 1000, PIN_DRUM_SENSE);
        }
    }
}
#endif

esp_err_t drv_drum_create(drv_drum_handle_t *out_handle)
{
    ESP_RETURN_ON_FALSE(out_handle, ESP_ERR_INVALID_ARG, TAG, "out_handle nulo");
    *out_handle = NULL;

    /* El rele arranca APAGADO: el nivel se fija antes y despues de configurar el pin. */
    gpio_set_level(PIN_DRUM_RELAY, DRUM_OFF_LEVEL);
    const gpio_config_t io = {
        .pin_bit_mask = 1ULL << PIN_DRUM_RELAY,
        .mode         = DRUM_PIN_MODE,
        .pull_up_en   = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&io), TAG, "gpio_config del rele fallo");
    gpio_set_level(PIN_DRUM_RELAY, DRUM_OFF_LEVEL);

    drv_drum_handle_t h = calloc(1, sizeof(struct drv_drum_s));
    ESP_RETURN_ON_FALSE(h, ESP_ERR_NO_MEM, TAG, "sin memoria");

#if CONFIG_DRUM_SENSE_PULSES
    h->min_gap_us = drum_min_gap_us(CONFIG_DRUM_SENSE_PPR, CONFIG_DRUM_MAX_RPM);
    h->stale_us   = drum_stale_us(CONFIG_DRUM_SENSE_PPR, CONFIG_DRUM_MIN_RPM);

    /* GPIO35 es solo entrada y NO tiene pull-up interno: la resistencia de 10 kohm a 3V3 es externa. */
    const gpio_config_t hall = {
        .pin_bit_mask = 1ULL << PIN_DRUM_SENSE,
        .mode         = GPIO_MODE_INPUT,
        .pull_up_en   = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_NEGEDGE,
    };
    esp_err_t e = gpio_config(&hall);
    if (e == ESP_OK) {
        const esp_err_t r = gpio_install_isr_service(0);
        e = (r == ESP_OK || r == ESP_ERR_INVALID_STATE) ? ESP_OK : r;   /* el ventilador ya pudo instalarlo */
    }
    if (e == ESP_OK) {
        e = gpio_isr_handler_add(PIN_DRUM_SENSE, hall_isr, h);
    }
    if (e != ESP_OK) {
        free(h);
        ESP_LOGE(TAG, "no se pudo preparar el sensor de giro: %s", esp_err_to_name(e));
        return e;
    }

    const BaseType_t ok = xTaskCreatePinnedToCore(drum_task, "drum", DRUM_TASK_STACK, h,
                                                  DRUM_TASK_PRIO, NULL, DRUM_TASK_CORE);
    if (ok != pdPASS) {
        gpio_isr_handler_remove(PIN_DRUM_SENSE);
        free(h);
        ESP_LOGE(TAG, "no se pudo crear la tarea");
        return ESP_ERR_NO_MEM;
    }
#endif

    ESP_LOGI(TAG, "Tambor AC listo, PARADO (%s en GPIO%d, arranque %d ms, sensor de giro %s)",
             DRUM_KIND, PIN_DRUM_RELAY, CONFIG_DRUM_SPINUP_MS, DRUM_SENSE_TXT);
    *out_handle = h;
    return ESP_OK;
}

void drv_drum_set(drv_drum_handle_t h, bool on)
{
    if (!h) {
        return;
    }
    portENTER_CRITICAL(&s_mux);
    if (on && !h->commanded) {
        h->on_tick = xTaskGetTickCount();
        h->on_count++;
#if CONFIG_DRUM_SENSE_PULSES
        h->have_pulse = false;     /* los pulsos de la vez anterior no valen */
        h->period_us = 0;
#endif
    }
    h->commanded = on;
    portEXIT_CRITICAL(&s_mux);
    drum_pin(on);
}

bool drv_drum_commanded(drv_drum_handle_t h)
{
    bool c = false;
    if (h) {
        portENTER_CRITICAL(&s_mux);
        c = h->commanded;
        portEXIT_CRITICAL(&s_mux);
    }
    return c;
}

bool drv_drum_running(drv_drum_handle_t h)
{
    return drv_drum_commanded(h);       /* rele cerrado */
}

bool drv_drum_spinning(drv_drum_handle_t h)
{
    bool ok = false;
    if (h) {
        portENTER_CRITICAL(&s_mux);
#if CONFIG_DRUM_SENSE_PULSES
        ok = ready_locked(h) && pulses_ok_locked(h);
#else
        ok = ready_locked(h);
#endif
        portEXIT_CRITICAL(&s_mux);
    }
    return ok;
}

uint32_t drv_drum_rpm(drv_drum_handle_t h)
{
    uint32_t rpm = 0;
#if CONFIG_DRUM_SENSE_PULSES
    if (h) {
        portENTER_CRITICAL(&s_mux);
        if (h->commanded && pulses_ok_locked(h)) {
            rpm = drum_rpm_from_period_us(h->period_us, CONFIG_DRUM_SENSE_PPR);
        }
        portEXIT_CRITICAL(&s_mux);
    }
#else
    (void)h;
#endif
    return rpm;
}

uint8_t drv_drum_power(drv_drum_handle_t h)
{
    return drv_drum_commanded(h) ? 100 : 0;     /* rele: todo o nada */
}

uint32_t drv_drum_cycles(drv_drum_handle_t h)
{
    uint32_t n = 0;
    if (h) {
        portENTER_CRITICAL(&s_mux);
        n = h->on_count;
        portEXIT_CRITICAL(&s_mux);
    }
    return n;
}

#else
typedef int drv_drum_ac_unused_t;   /* sin motor AC este archivo queda vacio */
#endif
