idf_component_register(SRCS "drv_drum.c" "drv_drum_ac.c" "drum_math.c"
                       INCLUDE_DIRS "include"
                       REQUIRES esp_driver_gpio esp_driver_ledc
                       PRIV_REQUIRES board_pins esp_timer)
