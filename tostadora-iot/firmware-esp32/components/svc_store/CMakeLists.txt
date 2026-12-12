idf_component_register(SRCS "svc_store.c"
                       INCLUDE_DIRS "include"
                       REQUIRES nvs_flash freertos
                       PRIV_REQUIRES log)
