#pragma once
/* Conversiones fecha civil <-> epoch UTC. Codigo puro (sin hardware): se prueba en el PC. */
#include <stdint.h>

uint32_t clock_civil_to_epoch(unsigned year, unsigned month, unsigned day,
                              unsigned hour, unsigned minute, unsigned second);

void clock_epoch_to_civil(uint32_t epoch, unsigned *year, unsigned *month, unsigned *day,
                          unsigned *hour, unsigned *minute, unsigned *second);
