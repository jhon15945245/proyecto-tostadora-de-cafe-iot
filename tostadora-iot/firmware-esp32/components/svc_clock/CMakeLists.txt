idf_component_register(SRCS "clock_math.c" "svc_clock.c"
                       INCLUDE_DIRS "include"
                       REQUIRES drv_ds3231
                       PRIV_REQUIRES log)
