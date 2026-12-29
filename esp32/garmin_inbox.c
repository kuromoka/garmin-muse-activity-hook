// Copyright (c) 2026 kuromoka
// Licensed under the MIT License (see LICENSE).

#include "sdkconfig.h"
#include "garmin_inbox.h"

#if CONFIG_GARMIN_INBOX_ENABLE

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "esp_crt_bundle.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "identity.h"
#include "noise_control.h"
#include "wifi_mgr.h"

static const char *TAG = "garmin_inbox";

#define POLL_BUF_SIZE 512
#define MESSAGE_BUF_SIZE 1024
#define MAX_CHAT_BODY_SIZE 2048

static const char *const DEFAULT_PROMPT =
    "Garmin activity completed ({sport}). "
    "Please check the latest activity via Garmin Connect Personal API and summarize it.";

static void format_prompt(const char *tmpl, const char *sport, char *out, size_t out_cap) {
    static const char placeholder[] = "{sport}";
    const size_t ph_len = sizeof(placeholder) - 1;
    const size_t sport_len = strlen(sport);
    size_t di = 0;

    for (const char *p = tmpl; *p && di < out_cap - 1;) {
        if (strncmp(p, placeholder, ph_len) == 0) {
            size_t copy = sport_len < (out_cap - 1 - di) ? sport_len : (out_cap - 1 - di);
            if (copy > 0) {
                memcpy(out + di, sport, copy);
                di += copy;
            }
            p += ph_len;
        } else {
            out[di++] = *p++;
        }
    }
    out[di] = '\0';
}

typedef struct {
    char buf[POLL_BUF_SIZE];
    size_t len;
} poll_resp_t;

static esp_err_t http_event_handler(esp_http_client_event_t *evt) {
    if (evt->event_id == HTTP_EVENT_ON_DATA && evt->user_data && evt->data && evt->data_len > 0) {
        poll_resp_t *resp = (poll_resp_t *)evt->user_data;
        size_t avail = sizeof(resp->buf) - 1 - resp->len;
        size_t copy = (size_t)evt->data_len < avail ? (size_t)evt->data_len : avail;
        if (copy > 0) {
            memcpy(resp->buf + resp->len, evt->data, copy);
            resp->len += copy;
            resp->buf[resp->len] = '\0';
        }
    }
    return ESP_OK;
}

static void on_chat_reply(void *ctx, int status, const uint8_t *data, size_t len, bool end) {
    (void)ctx;
    (void)data;
    (void)len;
    if (end) {
        ESP_LOGI(TAG, "POST /chat/stream finished (status=%d)", status);
    }
}

static bool send_to_muse(const char *sport_name) {
    const char *node = identity_paired_node_id();
    if (!node || !node[0]) {
        ESP_LOGW(TAG, "no paired node id yet");
        return false;
    }
    char safe_sport[32];
    size_t si = 0;
    for (const char *p = sport_name && sport_name[0] ? sport_name : "activity";
         *p && si < sizeof(safe_sport) - 1; p++) {
        char c = *p;
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
            (c >= '0' && c <= '9') || c == '-' || c == '_') {
            safe_sport[si++] = c;
        }
    }
    safe_sport[si] = '\0';

    const char *sport_val = safe_sport[0] ? safe_sport : "activity";
    const char *tmpl = CONFIG_GARMIN_INBOX_PROMPT[0] ? CONFIG_GARMIN_INBOX_PROMPT : DEFAULT_PROMPT;

    static char msg[MESSAGE_BUF_SIZE];
    format_prompt(tmpl, sport_val, msg, sizeof(msg));

    cJSON *body = cJSON_CreateObject();
    if (!body) {
        ESP_LOGW(TAG, "cJSON_CreateObject failed");
        return false;
    }
    cJSON_AddStringToObject(body, "node_id", node);
    if (CONFIG_GARMIN_INBOX_SESSION_ID[0]) {
        cJSON_AddStringToObject(body, "session_id", CONFIG_GARMIN_INBOX_SESSION_ID);
    }
    cJSON_AddStringToObject(body, "message", msg);
    cJSON_AddStringToObject(body, "output_modality", "text");

    char *json = cJSON_PrintUnformatted(body);
    cJSON_Delete(body);
    if (!json) {
        ESP_LOGW(TAG, "cJSON_PrintUnformatted failed");
        return false;
    }
    size_t json_len = strlen(json);
    if (json_len == 0 || json_len > MAX_CHAT_BODY_SIZE) {
        ESP_LOGW(TAG, "chat body too large (%u bytes)", (unsigned)json_len);
        cJSON_free(json);
        return false;
    }

    static const char *const headers[] = {"Content-Type", "application/json", NULL};
    int64_t id = noise_ctrl_req_open("POST", "/chat/stream", headers, false, on_chat_reply, NULL);
    if (!id) {
        ESP_LOGW(TAG, "noise_ctrl_req_open failed");
        cJSON_free(json);
        return false;
    }
    bool sent = noise_ctrl_req_send(id, json, json_len, true, 0);
    if (!sent) {
        noise_ctrl_req_cancel(id);
        ESP_LOGW(TAG, "noise_ctrl_req_send failed");
    }
    cJSON_free(json);
    if (!sent) {
        return false;
    }
    ESP_LOGI(TAG, "forwarded activity_completed (%s) to Muse", sport_val);
    return true;
}

static void poll_once(void) {
    static poll_resp_t resp;
    memset(&resp, 0, sizeof(resp));

    esp_http_client_config_t cfg = {
        .url = CONFIG_GARMIN_INBOX_POLL_URL,
        .method = HTTP_METHOD_GET,
        .timeout_ms = 10000,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .event_handler = http_event_handler,
        .user_data = &resp,
    };
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (!client) {
        ESP_LOGW(TAG, "http client init failed");
        return;
    }

    static char auth_hdr[192];
    int hn = snprintf(auth_hdr, sizeof(auth_hdr), "Bearer %s", CONFIG_GARMIN_INBOX_POLL_TOKEN);
    if (hn > 0 && (size_t)hn < sizeof(auth_hdr)) {
        esp_http_client_set_header(client, "Authorization", auth_hdr);
    }

    esp_err_t err = esp_http_client_perform(client);
    int status = err == ESP_OK ? esp_http_client_get_status_code(client) : -1;
    esp_http_client_cleanup(client);

    if (err != ESP_OK) {
        ESP_LOGW(TAG, "poll failed: %s", esp_err_to_name(err));
        return;
    }
    if (status == 204) {
        return;
    }
    if (status != 200) {
        ESP_LOGW(TAG, "poll HTTP %d", status);
        return;
    }

    const char *sport = "activity";
    cJSON *root = cJSON_Parse(resp.buf);
    if (root) {
        cJSON *sn = cJSON_GetObjectItemCaseSensitive(root, "sport_name");
        if (cJSON_IsString(sn) && sn->valuestring && sn->valuestring[0]) {
            sport = sn->valuestring;
        }
        send_to_muse(sport);
        cJSON_Delete(root);
    } else {
        ESP_LOGW(TAG, "invalid JSON from inbox");
    }
}

static void garmin_inbox_task(void *arg) {
    (void)arg;
    const TickType_t interval = pdMS_TO_TICKS((uint32_t)CONFIG_GARMIN_INBOX_POLL_INTERVAL_S * 1000U);
    vTaskDelay(pdMS_TO_TICKS(5000));
    ESP_LOGI(TAG, "polling started (interval=%ds)", CONFIG_GARMIN_INBOX_POLL_INTERVAL_S);
    while (1) {
        if (wifi_mgr_is_connected() && noise_ctrl_is_connected() && identity_paired_node_id()[0] != '\0') {
            poll_once();
        }
        vTaskDelay(interval);
    }
}

void garmin_inbox_start(void) {
    if (!CONFIG_GARMIN_INBOX_POLL_URL[0] || !CONFIG_GARMIN_INBOX_POLL_TOKEN[0]) {
        ESP_LOGW(TAG, "enabled without URL/token; idle");
        return;
    }
    if (xTaskCreate(garmin_inbox_task, "garmin_inbox", 8192, NULL, 3, NULL) != pdPASS) {
        ESP_LOGE(TAG, "failed to create task");
    }
}

#else

void garmin_inbox_start(void) {}

#endif
