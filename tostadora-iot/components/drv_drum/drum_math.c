#include "drum_math.h"

#define US_PER_MIN 60000000u

uint32_t drum_rpm_from_period_us(uint32_t period_us, unsigned ppr)
{
    if (period_us == 0 || ppr == 0) {
        return 0;
    }
    return (uint32_t)((uint64_t)US_PER_MIN / ((uint64_t)period_us * ppr));
}

bool drum_period_ok(uint32_t period_us, unsigned ppr, unsigned min_rpm, unsigned max_rpm)
{
    const uint32_t rpm = drum_rpm_from_period_us(period_us, ppr);
    return rpm != 0 && rpm >= min_rpm && rpm <= max_rpm;
}

uint32_t drum_min_gap_us(unsigned ppr, unsigned max_rpm)
{
    if (ppr == 0 || max_rpm == 0) {
        return 0;
    }
    return US_PER_MIN / (max_rpm * ppr) / 2u;
}

uint32_t drum_stale_us(unsigned ppr, unsigned min_rpm)
{
    if (ppr == 0 || min_rpm == 0) {
        return 0;
    }
    return US_PER_MIN / (min_rpm * ppr) * 3u / 2u;
}

bool drum_fresh(uint32_t now_us, uint32_t last_pulse_us, uint32_t stale_us)
{
    return (uint32_t)(now_us - last_pulse_us) <= stale_us;
}
