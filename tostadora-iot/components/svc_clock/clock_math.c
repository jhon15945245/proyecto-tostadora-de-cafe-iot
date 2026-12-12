#include "clock_math.h"

/* Algoritmo de dias desde la epoca (H. Hinnant), valido para el calendario gregoriano. */
static int64_t days_from_civil(int64_t y, unsigned m, unsigned d)
{
    y -= (m <= 2);
    const int64_t era = (y >= 0 ? y : y - 399) / 400;
    const unsigned yoe = (unsigned)(y - era * 400);
    const unsigned mp  = (m > 2) ? (m - 3) : (m + 9);
    const unsigned doy = (153 * mp + 2) / 5 + d - 1;
    const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + (int64_t)doe - 719468;
}

uint32_t clock_civil_to_epoch(unsigned year, unsigned month, unsigned day,
                              unsigned hour, unsigned minute, unsigned second)
{
    const int64_t days = days_from_civil((int64_t)year, month, day);
    const int64_t secs = days * 86400 + (int64_t)hour * 3600 + (int64_t)minute * 60 + (int64_t)second;
    return secs < 0 ? 0u : (uint32_t)secs;
}

void clock_epoch_to_civil(uint32_t epoch, unsigned *year, unsigned *month, unsigned *day,
                          unsigned *hour, unsigned *minute, unsigned *second)
{
    int64_t z = (int64_t)(epoch / 86400u);
    const uint32_t rem = epoch % 86400u;
    z += 719468;
    const int64_t era = (z >= 0 ? z : z - 146096) / 146097;
    const unsigned doe = (unsigned)(z - era * 146097);
    const unsigned yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    const int64_t y = (int64_t)yoe + era * 400;
    const unsigned doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    const unsigned mp = (5 * doy + 2) / 153;
    const unsigned d = doy - (153 * mp + 2) / 5 + 1;
    const unsigned m = (mp < 10) ? (mp + 3) : (mp - 9);
    *year   = (unsigned)(y + (m <= 2));
    *month  = m;
    *day    = d;
    *hour   = rem / 3600;
    *minute = (rem % 3600) / 60;
    *second = rem % 60;
}
