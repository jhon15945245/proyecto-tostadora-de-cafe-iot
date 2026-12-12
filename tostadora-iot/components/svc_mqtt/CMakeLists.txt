idf_component_register(SRCS "svc_mqtt.c"
                       INCLUDE_DIRS "include"
                       REQUIRES svc_clock svc_store svc_outbox
                       PRIV_REQUIRES esp_wifi esp_netif esp_event esp_timer log)
