#include "esp_log.h"
#include "svc_clock.h"

static const char *TAG = "svc_clock";
static drv_ds3231_handle_t s_rtc;

void svc_clock_init(drv_ds3231_handle_t rtc)
{
    s_rtc = rtc;
}

uint32_t svc_clock_epoch(void)
{
    if (!s_rtc) {
        return 0;
    }
    bool lost = false;
    if (drv_ds3231_lost_power(s_rtc, &lost) != ESP_OK || lost) {
        return 0;
    }
    rtc_datetime_t dt;
    if (drv_ds3231_get(s_rtc, &dt) != ESP_OK || dt.year < 2024) {
        return 0;
    }
    return clock_civil_to_epoch(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second);
}

esp_err_t svc_clock_set_epoch(uint32_t epoch)
{
    if (!s_rtc) {
        return ESP_ERR_INVALID_STATE;
    }
    unsigned y, mo, d, h, mi, s;
    clock_epoch_to_civil(epoch, &y, &mo, &d, &h, &mi, &s);
    const rtc_datetime_t dt = {
        .year = (uint16_t)y, .month = (uint8_t)mo, .day = (uint8_t)d,
        .hour = (uint8_t)h, .minute = (uint8_t)mi, .second = (uint8_t)s,
    };
    const esp_err_t err = drv_ds3231_set(s_rtc, &dt);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "no se pudo ajustar el RTC (%s)", esp_err_to_name(err));
    }
    return err;
}
