"""Embedded ESP32 / ESP8266 v5 modular Pull-OTA firmware templates (compile-time #if stripping, TLS-verified, HMAC-authenticated)."""

MASTER_CPP_TEMPLATE = r'''// =====================================================================
//  AirLift Studio v5 — Modular ESP32 Pull-OTA Runtime (Compile-Time #if)
// =====================================================================
#define AIRLIFT_OFFLINE_PROJECT    {AIRLIFT_OFFLINE_PROJECT}
#define AIRLIFT_INSTANT_BOOT       {AIRLIFT_INSTANT_BOOT}
#define AIRLIFT_PING_ENABLED       {AIRLIFT_PING_ENABLED}
#define AIRLIFT_PING_INTERVAL_SEC  {AIRLIFT_PING_INTERVAL_SEC}ULL
#define AIRLIFT_DEEP_SLEEP         {AIRLIFT_DEEP_SLEEP}
#define AIRLIFT_ENABLE_LAN         {AIRLIFT_ENABLE_LAN}
#define AIRLIFT_ENABLE_CLOUD       {AIRLIFT_ENABLE_CLOUD}
#define AIRLIFT_ENABLE_LAN_SERIAL  {AIRLIFT_ENABLE_LAN_SERIAL}
#define AIRLIFT_ENABLE_WAN_SERIAL  {AIRLIFT_ENABLE_WAN_SERIAL}
#define AIRLIFT_LED_ENABLED        {AIRLIFT_LED_ENABLED}
#define AIRLIFT_LED_PIN            {AIRLIFT_LED_PIN}
#define AIRLIFT_LED_ACTIVE_LOW     {AIRLIFT_LED_ACTIVE_LOW}
#define AIRLIFT_LED_USE_RGB        {AIRLIFT_LED_USE_RGB}
#define AIRLIFT_BOOT_BTN_PIN       {AIRLIFT_BOOT_BTN_PIN}

#define AIRLIFT_HAS_TLS            (AIRLIFT_ENABLE_CLOUD || AIRLIFT_ENABLE_WAN_SERIAL)
#define AIRLIFT_HAS_SERIAL_TEE     (AIRLIFT_ENABLE_LAN_SERIAL || AIRLIFT_ENABLE_WAN_SERIAL)
#define AIRLIFT_ANY_OTA            (AIRLIFT_ENABLE_LAN || AIRLIFT_ENABLE_CLOUD || AIRLIFT_ENABLE_WAN_SERIAL)

#include <Arduino.h>
#include <WiFi.h>
#if AIRLIFT_ENABLE_LAN
#include <WiFiUdp.h>
#endif
#if AIRLIFT_HAS_TLS
#include <WiFiClientSecure.h>
#include <time.h>
#endif
#if AIRLIFT_ANY_OTA
#include <HTTPClient.h>
#include <Update.h>
#include <ArduinoJson.h>
#include <mbedtls/md.h>
#include <mbedtls/sha256.h>
#endif
#include <Preferences.h>
#include <esp_ota_ops.h>
#include <esp_sleep.h>
#include <esp_timer.h>
#if AIRLIFT_OFFLINE_PROJECT
#include <esp_wifi.h>
#endif

// ---- User-supplied top-level includes (kept above Serial mirror macro) ----
{USER_INCLUDES}

// Arduino-ESP32 Core 2.x vs 3.x mbedtls_sha256 compatibility macros
#if AIRLIFT_ANY_OTA
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  #define AIRLIFT_SHA256_STARTS(ctx)       mbedtls_sha256_starts((ctx), 0)
  #define AIRLIFT_SHA256_UPDATE(ctx, d, l) mbedtls_sha256_update((ctx), (d), (l))
  #define AIRLIFT_SHA256_FINISH(ctx, out)  mbedtls_sha256_finish((ctx), (out))
#else
  #define AIRLIFT_SHA256_STARTS(ctx)       mbedtls_sha256_starts_ret((ctx), 0)
  #define AIRLIFT_SHA256_UPDATE(ctx, d, l) mbedtls_sha256_update_ret((ctx), (d), (l))
  #define AIRLIFT_SHA256_FINISH(ctx, out)  mbedtls_sha256_finish_ret((ctx), (out))
#endif
#endif

// ---- Compile-time configuration injected by AirLift Studio v5 ----
static const char*    AIRLIFT_CFG_SSID          = "{WIFI_SSID}";
static const char*    AIRLIFT_CFG_PASS          = "{WIFI_PASS}";
static const int      AIRLIFT_UPDATE_WIFI       = {UPDATE_WIFI};
static const char*    AIRLIFT_CFG_API_BASE      = "{API_BASE_URL}";
static const char*    AIRLIFT_CFG_CLOUD_GLOBAL  = "{CLOUD_GLOBAL_MANIFEST_URL}";
static const char*    AIRLIFT_CFG_CLOUD_FL      = "{CLOUD_MANIFEST_URL}";
static const char*    AIRLIFT_CFG_CLOUD_DEV     = "{CLOUD_DEVICE_MANIFEST_URL}";
static const char*    AIRLIFT_CFG_FLEET         = "{FLEET_ID}";
static const char*    AIRLIFT_CFG_DEVICE        = "{DEVICE_ID}";
static const char*    AIRLIFT_CFG_TOKEN         = "{DEVICE_TOKEN}";
static const int      AIRLIFT_FORCE_IDENTITY    = {FORCE_IDENTITY};
static const int      AIRLIFT_CURRENT_BUILD     = {CURRENT_BUILD};
static const int      AIRLIFT_NET_MODE          = {NET_MODE};
static const int      AIRLIFT_AP_WINDOW_MIN     = {AP_WINDOW_MIN};
static const int      AIRLIFT_WIFI_ATTEMPTS     = {WIFI_ATTEMPTS};
#if AIRLIFT_ENABLE_LAN
static const uint16_t AIRLIFT_UDP_PORT          = 53535;
#endif
#if AIRLIFT_ENABLE_LAN_SERIAL
static const uint16_t AIRLIFT_WSERIAL_PORT      = 2323;
#endif

#if AIRLIFT_HAS_TLS
static const char WIFEY_ROOT_CA_BUNDLE[] PROGMEM = R"PEM(
// GTS Root R4
-----BEGIN CERTIFICATE-----
MIICCTCCAY6gAwIBAgINAgPlwGjvYxqccpBQUjAKBggqhkjOPQQDAzBHMQswCQYD
VQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEUMBIG
A1UEAxMLR1RTIFJvb3QgUjQwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAwMDAw
WjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2Vz
IExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjQwdjAQBgcqhkjOPQIBBgUrgQQAIgNi
AATzdHOnaItgrkO4NcWBMHtLSZ37wWHO5t5GvWvVYRg1rkDdc/eJkTBa6zzuhXyi
QHY7qca4R9gq55KRanPpsXI5nymfopjTX15YhmUPoYRlBtHci8nHc8iMai/lxKvR
HYqjQjBAMA4GA1UdDwEB/wQEAwIBhjAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQW
BBSATNbrdP9JNqPV2Py1PsVq8JQdjDAKBggqhkjOPQQDAwNpADBmAjEA6ED/g94D
9J+uHXqnLrmvT/aDHQ4thQEd0dlq7A/Cr8deVl5c1RxYIigL9zC2L7F8AjEA8GE8
p/SgguMh1YQdc4acLa/KNJvxn7kjNuK8YAOdgLOaVsjh4rsUecrNIdSUtUlD
-----END CERTIFICATE-----

// ISRG Root X1
-----BEGIN CERTIFICATE-----
MIIFazCCA1OgAwIBAgIRAIIQz7DSQONZRGPgu2OCiwAwDQYJKoZIhvcNAQELBQAw
TzELMAkGA1UEBhMCVVMxKTAnBgNVBAoTIEludGVybmV0IFNlY3VyaXR5IFJlc2Vh
cmNoIEdyb3VwMRUwEwYDVQQDEwxJU1JHIFJvb3QgWDEwHhcNMTUwNjA0MTEwNDM4
WhcNMzUwNjA0MTEwNDM4WjBPMQswCQYDVQQGEwJVUzEpMCcGA1UEChMgSW50ZXJu
ZXQgU2VjdXJpdHkgUmVzZWFyY2ggR3JvdXAxFTATBgNVBAMTDElTUkcgUm9vdCBY
MTCCAiIwDQYJKoZIhvcNAQEBBQADggIPADCCAgoCggIBAK3oJHP0FDfzm54rVygc
h77ct984kIxuPOZXoHj3dcKi/vVqbvYATyjb3miGbESTtrFj/RQSa78f0uoxmyF+
0TM8ukj13Xnfs7j/EvEhmkvBioZxaUpmZmyPfjxwv60pIgbz5MDmgK7iS4+3mX6U
A5/TR5d8mUgjU+g4rk8Kb4Mu0UlXjIB0ttov0DiNewNwIRt18jA8+o+u3dpjq+sW
T8KOEUt+zwvo/7V3LvSye0rgTBIlDHCNAymg4VMk7BPZ7hm/ELNKjD+Jo2FR3qyH
B5T0Y3HsLuJvW5iB4YlcNHlsdu87kGJ55tukmi8mxdAQ4Q7e2RCOFvu396j3x+UC
B5iPNgiV5+I3lg02dZ77DnKxHZu8A/lJBdiB3QW0KtZB6awBdpUKD9jf1b0SHzUv
KBds0pjBqAlkd25HN7rOrFleaJ1/ctaJxQZBKT5ZPt0m9STJEadao0xAH0ahmbWn
OlFuhjuefXKnEgV4We0+UXgVCwOPjdAvBbI+e0ocS3MFEvzG6uBQE3xDk3SzynTn
jh8BCNAw1FtxNrQHusEwMFxIt4I7mKZ9YIqioymCzLq9gwQbooMDQaHWBfEbwrbw
qHyGO0aoSCqI3Haadr8faqU9GY/rOPNk3sgrDQoo//fb4hVC1CLQJ13hef4Y53CI
rU7m2Ys6xt0nUW7/vGT1M0NPAgMBAAGjQjBAMA4GA1UdDwEB/wQEAwIBBjAPBgNV
HRMBAf8EBTADAQH/MB0GA1UdDgQWBBR5tFnme7bl5AFzgAiIyBpY9umbbjANBgkq
hkiG9w0BAQsFAAOCAgEAVR9YqbyyqFDQDLHYGmkgJykIrGF1XIpu+ILlaS/V9lZL
ubhzEFnTIZd+50xx+7LSYK05qAvqFyFWhfFQDlnrzuBZ6brJFe+GnY+EgPbk6ZGQ
3BebYhtF8GaV0nxvwuo77x/Py9auJ/GpsMiu/X1+mvoiBOv/2X/qkSsisRcOj/KK
NFtY2PwByVS5uCbMiogziUwthDyC3+6WVwW6LLv3xLfHTjuCvjHIInNzktHCgKQ5
ORAzI4JMPJ+GslWYHb4phowim57iaztXOoJwTdwJx4nLCgdNbOhdjsnvzqvHu7Ur
TkXWStAmzOVyyghqpZXjFaH3pO3JLF+l+/+sKAIuvtd7u+Nxe5AW0wdeRlN8NwdC
jNPElpzVmbUq4JUagEiuTDkHzsxHpFKVK7q4+63SM1N95R1NbdWhscdCb+ZAJzVc
oyi3B43njTOQ5yOf+1CceWxG1bQVs5ZufpsMljq4Ui0/1lvh+wjChP4kqKOJ2qxq
4RgqsahDYVvTH9w7jXbyLeiNdd8XM2w9U/t7y0Ff/9yi0GE44Za4rF2LN9d11TPA
mRGunUHBcnWEvgJBQl9nJEiU0Zsnvgc/ubhPgXRR4Xq37Z0j4r7g1SgEEzwxA57d
emyPxgcYxn/eR44/KJ4EBs+lVDR3veyJm+kXQ99b21/+jh5Xos1AnX5iItreGCc=
-----END CERTIFICATE-----

// DigiCert Global Root G2
-----BEGIN CERTIFICATE-----
MIIDjjCCAnagAwIBAgIQAzrx5qcRqaC7KGSxHQn65TANBgkqhkiG9w0BAQsFADBh
MQswCQYDVQQGEwJVUzEVMBMGA1UEChMMRGlnaUNlcnQgSW5jMRkwFwYDVQQLExB3
d3cuZGlnaWNlcnQuY29tMSAwHgYDVQQDExdEaWdpQ2VydCBHbG9iYWwgUm9vdCBH
MjAeFw0xMzA4MDExMjAwMDBaFw0zODAxMTUxMjAwMDBaMGExCzAJBgNVBAYTAlVT
MRUwEwYDVQQKEwxEaWdpQ2VydCBJbmMxGTAXBgNVBAsTEHd3dy5kaWdpY2VydC5j
b20xIDAeBgNVBAMTF0RpZ2lDZXJ0IEdsb2JhbCBSb290IEcyMIIBIjANBgkqhkiG
9w0BAQEFAAOCAQ8AMIIBCgKCAQEAuzfNNNx7a8myaJCtSnX/RrohCgiN9RlUyfuI
2/Ou8jqJkTx65qsGGmvPrC3oXgkkRLpimn7Wo6h+4FR1IAWsULecYxpsMNzaHxmx
1x7e/dfgy5SDN67sH0NO3Xss0r0upS/kqbitOtSZpLYl6ZtrAGCSYP9PIUkY92eQ
q2EGnI/yuum06ZIya7XzV+hdG82MHauVBJVJ8zUtluNJbd134/tJS7SsVQepj5Wz
tCO7TG1F8PapspUwtP1MVYwnSlcUfIKdzXOS0xZKBgyMUNGPHgm+F6HmIcr9g+UQ
vIOlCsRnKPZzFBQ9RnbDhxSJITRNrw9FDKZJobq7nMWxM4MphQIDAQABo0IwQDAP
BgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIBhjAdBgNVHQ4EFgQUTiJUIBiV
5uNu5g/6+rkS7QYXjzkwDQYJKoZIhvcNAQELBQADggEBAGBnKJRvDkhj6zHd6mcY
1Yl9PMWLSn/pvtsrF9+wX3N3KjITOYFnQoQj8kVnNeyIv/iPsGEMNKSuIEyExtv4
NeF22d+mQrvHRAiGfzZ0JFrabA0UWTW98kndth/Jsw1HKj2ZL7tcu7XUIOGZX1NG
Fdtom/DzMNU+MeKNhJ7jitralj41E6Vf8PlwUHBHQRFXGU7Aj64GxJUTFy8bJZ91
8rGOmaFvE7FBcf6IKshPECBV1/MUReXgRPTqh5Uykw7+U0b6LJ3/iyK5S9kJRaTe
pLiaWN0bfVKfjllDiIGknibVb63dDcY3fe0Dkhvld1927jyNxF1WW6LZZm6zNTfl
MrY=
-----END CERTIFICATE-----
)PEM";
#endif

// ---- Persistent RTC State (Deep Sleep & Long Interval Safe) ----
#if defined(ESP32)
RTC_DATA_ATTR static uint32_t g_rtc_magic       = 0;
RTC_DATA_ATTR static uint64_t g_rtc_elapsed_sec = 0;
RTC_DATA_ATTR static uint8_t  g_rtc_ota_due     = 0;
#endif
static const uint32_t AIRLIFT_RTC_MAGIC = 0x414C3530UL; // "AL50"

// ---- Runtime state stored in ESP32 NVS ("airlift_prefs") ----
static Preferences g_prefs;
static String      g_ssid;
static String      g_pass;
static String      g_fleet;
static String      g_device_id;
static String      g_token;
static String      g_api_base;
static String      g_cloud_global;
static String      g_cloud_fl;
static String      g_cloud_dev;
static int         g_applied_build = 0;
static int         g_pending_build = 0;
static uint8_t     g_saved_bssid[6] = {0};
static int32_t     g_saved_channel  = 0;
static bool        g_has_saved_bssid = false;

static bool        g_boot_confirmed = false;
static bool        g_wifi_active    = false;
static volatile bool g_force_check_now = false;
static volatile bool g_bg_check_running = false;
static uint64_t    g_last_poll_sec  = 0;
static unsigned long g_last_beacon_ms = 0;
#if AIRLIFT_HAS_TLS
static bool        g_time_synced    = false;
#endif
#if AIRLIFT_ENABLE_LAN
static WiFiUDP     g_udp;
static String      g_seen_nonces[8];
static int         g_nonce_idx = 0;
#endif
#if AIRLIFT_ENABLE_LAN_SERIAL
static WiFiServer  g_wserver(AIRLIFT_WSERIAL_PORT);
static WiFiClient  g_wclient;
static bool        g_wclient_authed = false;
static bool        g_wclient_waiting = false;
static String      g_wclient_nonce = "";
static unsigned long g_wclient_connect_ms = 0;
static String      g_wclient_rxline = "";
#endif
#if AIRLIFT_ENABLE_WAN_SERIAL
static WiFiClientSecure g_wan_tls_client;
static WiFiClient       g_wan_tcp_client;
static bool             g_wan_use_tls = true;
static bool             g_wan_authed = false;
static bool             g_wan_connected = false;
static String           g_wan_session_id = "";
static String           g_wan_dead_session_id = "";
static String           g_wan_host = "";
static uint16_t         g_wan_port = 0;
static int              g_wan_retries = 0;
static unsigned long    g_wan_next_retry_ms = 0;
static String           g_wan_rxline = "";
static int              g_wan_last_flash_ok = 0;
#endif

static inline uint64_t airlift_uptime_sec() {
  return (uint64_t)(esp_timer_get_time() / 1000000ULL);
}

static inline uint64_t airlift_total_sec() {
  return g_rtc_elapsed_sec + airlift_uptime_sec();
}

// ---- Board-Aware Built-in LED Feedback ----
#if AIRLIFT_LED_ENABLED
static void airlift_led_write(bool on) {
#if AIRLIFT_LED_USE_RGB && defined(RGB_BUILTIN) && defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  if (on) neopixelWrite(RGB_BUILTIN, 0, 24, 24);
  else neopixelWrite(RGB_BUILTIN, 0, 0, 0);
#elif AIRLIFT_LED_PIN >= 0
  digitalWrite(AIRLIFT_LED_PIN, AIRLIFT_LED_ACTIVE_LOW ? (on ? LOW : HIGH) : (on ? HIGH : LOW));
#elif defined(LED_BUILTIN)
  digitalWrite(LED_BUILTIN, AIRLIFT_LED_ACTIVE_LOW ? (on ? LOW : HIGH) : (on ? HIGH : LOW));
#else
  (void)on;
#endif
}

static void airlift_led_init() {
#if AIRLIFT_LED_USE_RGB && defined(RGB_BUILTIN)
  airlift_led_write(false);
#elif AIRLIFT_LED_PIN >= 0
  pinMode(AIRLIFT_LED_PIN, OUTPUT);
  airlift_led_write(false);
#elif defined(LED_BUILTIN)
  pinMode(LED_BUILTIN, OUTPUT);
  airlift_led_write(false);
#endif
}

static void airlift_led_release() {
  airlift_led_write(false);
#if AIRLIFT_LED_PIN >= 0
  pinMode(AIRLIFT_LED_PIN, INPUT);
#elif defined(LED_BUILTIN) && !AIRLIFT_LED_USE_RGB
  pinMode(LED_BUILTIN, INPUT);
#endif
}

static void airlift_led_pattern(int count, int on_ms, int off_ms) {
  for (int i = 0; i < count; i++) {
    airlift_led_write(true);
    delay(on_ms);
    airlift_led_write(false);
    if (i + 1 < count) delay(off_ms);
  }
}

static void airlift_led_connected() {
  airlift_led_write(true);
  delay(1200);
  airlift_led_write(false);
}
#else
static inline void airlift_led_write(bool) {}
static inline void airlift_led_init() {}
static inline void airlift_led_release() {}
static inline void airlift_led_pattern(int, int, int) {}
static inline void airlift_led_connected() {}
#endif

// ---- Crypto Helpers (compiled only when OTA/LAN/WAN needs them) ----
#if AIRLIFT_ANY_OTA
static String _airlift_hex(const uint8_t* buf, size_t len) {
  static const char hx[] = "0123456789abcdef";
  String s;
  s.reserve(len * 2);
  for (size_t i = 0; i < len; ++i) {
    s += hx[(buf[i] >> 4) & 0x0F];
    s += hx[buf[i] & 0x0F];
  }
  return s;
}

static String airlift_sha256_str(const String& msg) {
  uint8_t out[32];
  mbedtls_sha256_context ctx;
  mbedtls_sha256_init(&ctx);
  AIRLIFT_SHA256_STARTS(&ctx);
  AIRLIFT_SHA256_UPDATE(&ctx, (const unsigned char*)msg.c_str(), msg.length());
  AIRLIFT_SHA256_FINISH(&ctx, out);
  mbedtls_sha256_free(&ctx);
  return _airlift_hex(out, 32);
}

static String airlift_hmac_sha256(const String& key, const String& msg) {
  uint8_t out[32];
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  mbedtls_md_setup(&ctx, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 1);
  mbedtls_md_hmac_starts(&ctx, (const unsigned char*)key.c_str(), key.length());
  mbedtls_md_hmac_update(&ctx, (const unsigned char*)msg.c_str(), msg.length());
  mbedtls_md_hmac_finish(&ctx, out);
  mbedtls_md_free(&ctx);
  return _airlift_hex(out, 32);
}

static bool airlift_const_eq(const String& a, const String& b) {
  if (a.length() != b.length() || a.length() == 0) return false;
  uint8_t diff = 0;
  for (size_t i = 0; i < a.length(); ++i) diff |= (uint8_t)(a[i] ^ b[i]);
  return diff == 0;
}

static bool airlift_is_private_lan_server(const String& url) {
  if (!url.startsWith("http://")) return false;
  String rest = url.substring(7);
  int slash = rest.indexOf('/');
  if (slash > 0) rest = rest.substring(0, slash);
  int colon = rest.indexOf(':');
  if (colon > 0) rest = rest.substring(0, colon);
  IPAddress ip;
  if (!ip.fromString(rest)) return false;
  if (ip[0] == 10) return true;
  if (ip[0] == 192 && ip[1] == 168) return true;
  if (ip[0] == 172 && ip[1] >= 16 && ip[1] <= 31) return true;
  return false;
}

static void airlift_random_nonce(char out[17]) {
  uint8_t raw[8];
  for (int i = 0; i < 8; i += 4) {
    uint32_t r = esp_random();
    memcpy(raw + i, &r, 4);
  }
  static const char hx[] = "0123456789abcdef";
  for (int i = 0; i < 8; ++i) {
    out[i * 2] = hx[(raw[i] >> 4) & 0x0F];
    out[i * 2 + 1] = hx[raw[i] & 0x0F];
  }
  out[16] = '\0';
}
#endif

#if AIRLIFT_ENABLE_LAN
static bool airlift_nonce_seen_or_record(const String& nonce) {
  if (nonce.length() < 8) return true;
  for (int i = 0; i < 8; ++i) if (g_seen_nonces[i] == nonce) return true;
  g_seen_nonces[g_nonce_idx] = nonce;
  g_nonce_idx = (g_nonce_idx + 1) % 8;
  return false;
}
#endif

// ---- Serial Tee Stream (compiled ONLY when LAN or WAN Serial is enabled!) ----
#if AIRLIFT_HAS_SERIAL_TEE
static inline void airlift_wan_write_byte(uint8_t b);

class AirLiftMirrorStream : public Stream {
public:
  int available() override { return ::Serial.available(); }
  int read() override { return ::Serial.read(); }
  int peek() override { return ::Serial.peek(); }
  void flush() override { ::Serial.flush(); }
  size_t write(uint8_t b) override {
#if AIRLIFT_ENABLE_LAN_SERIAL
    if (g_wclient && g_wclient.connected() && g_wclient_authed) g_wclient.write(b);
#endif
#if AIRLIFT_ENABLE_WAN_SERIAL
    airlift_wan_write_byte(b);
#endif
    return ::Serial.write(b);
  }
  size_t write(const uint8_t* buf, size_t len) override {
#if AIRLIFT_ENABLE_LAN_SERIAL
    if (g_wclient && g_wclient.connected() && g_wclient_authed) g_wclient.write(buf, len);
#endif
#if AIRLIFT_ENABLE_WAN_SERIAL
    for (size_t i = 0; i < len; ++i) airlift_wan_write_byte(buf[i]);
#endif
    return ::Serial.write(buf, len);
  }
  using Print::write;
  void begin(unsigned long baud) { ::Serial.begin(baud); }
  operator bool() { return (bool)::Serial; }
};
static AirLiftMirrorStream g_airlift_serial;
#endif

#if AIRLIFT_ENABLE_WAN_SERIAL
static inline Client* _wan_sock() {
  return g_wan_use_tls ? (Client*)&g_wan_tls_client : (Client*)&g_wan_tcp_client;
}
static inline void airlift_wan_write_byte(uint8_t b) {
  if (g_wan_connected && g_wan_authed) _wan_sock()->write(b);
}
static void airlift_wan_close(bool mark_dead) {
  if (mark_dead && g_wan_session_id.length()) g_wan_dead_session_id = g_wan_session_id;
  if (_wan_sock()->connected()) _wan_sock()->stop();
  g_wan_connected = false;
  g_wan_authed = false;
  g_wan_rxline = "";
}
#else
static inline void airlift_wan_write_byte(uint8_t) {}
#endif

// ---- LAN Wireless Serial Server (TCP :2323) ----
#if AIRLIFT_ENABLE_LAN_SERIAL
static void airlift_service_wserial() {
  if (g_wserver.hasClient()) {
    WiFiClient incoming = g_wserver.available();
    if (g_wclient) g_wclient.stop();
    g_wclient = incoming;
    g_wclient_authed = false;
    g_wclient_waiting = true;
    g_wclient_rxline = "";
    g_wclient_connect_ms = millis();
    char nb[17];
    airlift_random_nonce(nb);
    g_wclient_nonce = String(nb);
    g_wclient.print("AIRLIFT_CHALLENGE " + g_wclient_nonce + "\n");
  }
  if (!g_wclient || !g_wclient.connected()) {
    g_wclient_authed = false;
    g_wclient_waiting = false;
    return;
  }
  if (g_wclient_waiting && (millis() - g_wclient_connect_ms > 3500)) {
    g_wclient.print("AIRLIFT_ERR timeout\n");
    g_wclient.stop();
    g_wclient_waiting = false;
    return;
  }
  while (g_wclient.available()) {
    char c = (char)g_wclient.read();
    if (c == '\r') continue;
    if (c == '\n') {
      String line = g_wclient_rxline;
      g_wclient_rxline = "";
      if (!g_wclient_authed) {
        if (line.startsWith("AIRLIFT_AUTH ")) {
          String sig = line.substring(13); sig.trim();
          String expected = airlift_hmac_sha256(g_token, "wserial:" + g_wclient_nonce);
          if (airlift_const_eq(sig, expected)) {
            g_wclient_authed = true;
            g_wclient_waiting = false;
            g_wclient.print("AIRLIFT_OK\n");
            ::Serial.println("[AirLift v5] LAN Serial client authenticated.");
          } else {
            g_wclient.print("AIRLIFT_ERR auth\n");
            g_wclient.stop();
            g_wclient_waiting = false;
          }
        } else {
          g_wclient.print("AIRLIFT_ERR expected_auth\n");
          g_wclient.stop();
          g_wclient_waiting = false;
        }
        return;
      } else {
        line.trim();
        if (line == "AIRLIFT_CMD_CHECK_OTA") g_force_check_now = true;
        else if (line == "AIRLIFT_PING") g_wclient.print("AIRLIFT_PONG\n");
      }
    } else if (g_wclient_rxline.length() < 256) {
      g_wclient_rxline += c;
    }
  }
}
#endif

// ---- TLS Time Sync (compiled ONLY when Cloud or WAN Serial enabled) ----
#if AIRLIFT_HAS_TLS
static void airlift_sync_time() {
  if (g_time_synced) return;
  configTime(0, 0, "pool.ntp.org", "time.google.com", "time.cloudflare.com");
  time_t now = time(nullptr);
  int tries = 0;
  while (now < 1700000000UL && tries < 20) {
    delay(250);
    now = time(nullptr);
    tries++;
  }
  if (now >= 1700000000UL) g_time_synced = true;
}
#endif

static void airlift_load_prefs() {
  g_prefs.begin("airlift_prefs", false);
  g_ssid          = g_prefs.getString("wifi_ssid", "");
  g_pass          = g_prefs.getString("wifi_pass", "");
  g_fleet         = g_prefs.getString("fleet_id", "");
  g_device_id     = g_prefs.getString("device_id", "");
  g_token         = g_prefs.getString("device_token", "");
  g_api_base      = g_prefs.getString("api_base", "");
  g_cloud_global  = g_prefs.getString("cloud_global", "");
  g_cloud_fl      = g_prefs.getString("cloud_fl", "");
  g_cloud_dev     = g_prefs.getString("cloud_dev", "");
  g_applied_build = g_prefs.getInt("applied_build", 0);
  g_pending_build = g_prefs.getInt("pending_build", 0);
  g_saved_channel = g_prefs.getInt("wifi_ch", 0);
  if (g_prefs.getBytesLength("wifi_bssid") == 6) {
    g_prefs.getBytes("wifi_bssid", g_saved_bssid, 6);
    g_has_saved_bssid = (g_saved_channel > 0);
  }
  if (AIRLIFT_FORCE_IDENTITY) {
    g_fleet         = AIRLIFT_CFG_FLEET;
    g_device_id     = AIRLIFT_CFG_DEVICE;
    g_token         = AIRLIFT_CFG_TOKEN;
    g_applied_build = AIRLIFT_CURRENT_BUILD;
    g_pending_build = 0;
    g_prefs.putString("fleet_id", g_fleet);
    g_prefs.putString("device_id", g_device_id);
    g_prefs.putString("device_token", g_token);
    g_prefs.putInt("applied_build", g_applied_build);
    g_prefs.putInt("pending_build", 0);
  }
  if (AIRLIFT_UPDATE_WIFI && strlen(AIRLIFT_CFG_SSID) > 0) {
    if (g_ssid != AIRLIFT_CFG_SSID || g_pass != AIRLIFT_CFG_PASS) {
      g_has_saved_bssid = false;
      g_saved_channel = 0;
      g_prefs.putInt("wifi_ch", 0);
    }
    g_ssid = AIRLIFT_CFG_SSID;
    g_pass = AIRLIFT_CFG_PASS;
    g_prefs.putString("wifi_ssid", g_ssid);
    g_prefs.putString("wifi_pass", g_pass);
  }
  if (strlen(AIRLIFT_CFG_API_BASE) > 0) {
    g_api_base = AIRLIFT_CFG_API_BASE;
    g_prefs.putString("api_base", g_api_base);
  }
  if (strlen(AIRLIFT_CFG_CLOUD_GLOBAL) > 0) {
    g_cloud_global = AIRLIFT_CFG_CLOUD_GLOBAL;
    g_prefs.putString("cloud_global", g_cloud_global);
  } else if (AIRLIFT_FORCE_IDENTITY) {
    g_cloud_global = "";
    g_prefs.putString("cloud_global", "");
  }
  if (strlen(AIRLIFT_CFG_CLOUD_FL) > 0) {
    g_cloud_fl = AIRLIFT_CFG_CLOUD_FL;
    g_prefs.putString("cloud_fl", g_cloud_fl);
  } else if (AIRLIFT_FORCE_IDENTITY) {
    g_cloud_fl = "";
    g_prefs.putString("cloud_fl", "");
  }
  if (strlen(AIRLIFT_CFG_CLOUD_DEV) > 0) {
    g_cloud_dev = AIRLIFT_CFG_CLOUD_DEV;
    g_prefs.putString("cloud_dev", g_cloud_dev);
  } else if (AIRLIFT_FORCE_IDENTITY) {
    g_cloud_dev = "";
    g_prefs.putString("cloud_dev", "");
  }
  if (g_applied_build == 0 && AIRLIFT_CURRENT_BUILD > 0) {
    g_applied_build = AIRLIFT_CURRENT_BUILD;
    g_prefs.putInt("applied_build", g_applied_build);
  }
  if (g_rtc_magic != AIRLIFT_RTC_MAGIC) {
    g_rtc_magic = AIRLIFT_RTC_MAGIC;
    g_rtc_elapsed_sec = 0;
    g_rtc_ota_due = g_prefs.getUChar("ota_due", 0);
  }
}

static bool airlift_boot_button_held() {
#if AIRLIFT_BOOT_BTN_PIN >= 0
  pinMode(AIRLIFT_BOOT_BTN_PIN, INPUT_PULLUP);
  if (digitalRead(AIRLIFT_BOOT_BTN_PIN) != LOW) return false;
  unsigned long t0 = millis();
  while (millis() - t0 < 320) {
    if (digitalRead(AIRLIFT_BOOT_BTN_PIN) != LOW) return false;
    delay(15);
  }
  return true;
#else
  return false;
#endif
}

static int airlift_running_build() {
  if (g_pending_build > 0) {
#if defined(ESP_OTA_IMG_PENDING_VERIFY)
    esp_ota_img_states_t ota_state;
    const esp_partition_t* running = esp_ota_get_running_partition();
    if (running && esp_ota_get_state_partition(running, &ota_state) == ESP_OK) {
      if (ota_state == ESP_OTA_IMG_PENDING_VERIFY) {
        return g_pending_build;
      }
      if (ota_state == ESP_OTA_IMG_VALID) {
        // Bootloader rolled back to the previous valid slot; clear failed pending build
        g_pending_build = 0;
        g_prefs.putInt("pending_build", 0);
      }
    } else {
      return g_pending_build;
    }
#else
    return g_pending_build;
#endif
  }
  return g_applied_build > 0 ? g_applied_build : AIRLIFT_CURRENT_BUILD;
}

static void airlift_save_bssid_cache() {
  uint8_t* bssid = WiFi.BSSID();
  int32_t ch = WiFi.channel();
  if (bssid && ch > 0) {
    memcpy(g_saved_bssid, bssid, 6);
    g_saved_channel = ch;
    g_has_saved_bssid = true;
    g_prefs.putBytes("wifi_bssid", g_saved_bssid, 6);
    g_prefs.putInt("wifi_ch", g_saved_channel);
  }
}

static bool airlift_wifi_connect_fast() {
  if (!g_ssid.length()) return false;
  if (WiFi.status() == WL_CONNECTED) { g_wifi_active = true; return true; }
  WiFi.mode(AIRLIFT_NET_MODE == 1 ? WIFI_AP_STA : WIFI_STA);

  // Fast Resume using saved BSSID + channel (~1-2s vs ~6s full scan)
  if (g_has_saved_bssid && g_saved_channel > 0) {
    WiFi.begin(g_ssid.c_str(), g_pass.c_str(), g_saved_channel, g_saved_bssid);
    unsigned long t0 = millis();
    bool blink = false;
    while (WiFi.status() != WL_CONNECTED && (millis() - t0) < 3500) {
      airlift_led_write(blink = !blink);
      delay(500);
    }
    if (WiFi.status() == WL_CONNECTED) {
      g_wifi_active = true;
      airlift_led_connected();
      ::Serial.print(F("[AirLift] WiFi connected: "));
      ::Serial.print(WiFi.localIP());
      ::Serial.print(F(" (build #"));
      ::Serial.print(airlift_running_build());
      ::Serial.println(F(")"));
      return true;
    }
    // Router changed channel or board moved: clear stale cache
    g_has_saved_bssid = false;
    g_saved_channel = 0;
    g_prefs.putInt("wifi_ch", 0);
    WiFi.disconnect(false);
  }

  WiFi.begin(g_ssid.c_str(), g_pass.c_str());
  unsigned long t0 = millis();
  bool blink = false;
  while (WiFi.status() != WL_CONNECTED && (millis() - t0) < 8000) {
    airlift_led_write(blink = !blink);
    delay(500);
  }
  if (WiFi.status() == WL_CONNECTED) {
    g_wifi_active = true;
    airlift_save_bssid_cache();
    airlift_led_connected();
    ::Serial.print(F("[AirLift] WiFi connected: "));
    ::Serial.print(WiFi.localIP());
    ::Serial.print(F(" (build #"));
    ::Serial.print(airlift_running_build());
    ::Serial.println(F(")"));
    return true;
  }
  ::Serial.print(F("[AirLift] WiFi connect failed (ssid len="));
  ::Serial.print((int)g_ssid.length());
  ::Serial.println(F(")"));
  airlift_led_pattern(5, 70, 70);
  return false;
}

static void airlift_wifi_shutdown_clean() {
#if AIRLIFT_ENABLE_WAN_SERIAL
  airlift_wan_close(false);
#endif
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
#if AIRLIFT_OFFLINE_PROJECT
  esp_wifi_stop();
#endif
  g_wifi_active = false;
  airlift_led_release();
}

// ---- Outbound Pinggy WAN Serial Client ----
#if AIRLIFT_ENABLE_WAN_SERIAL
static void airlift_wan_try_connect(const String& host, uint16_t port, bool use_tls, const String& session_id) {
  if (!host.length() || port == 0 || !session_id.length()) return;
  if (session_id == g_wan_dead_session_id) return;
  if (g_wan_connected && g_wan_session_id == session_id) return;
  if (g_wan_session_id != session_id) {
    g_wan_retries = 0;
    g_wan_next_retry_ms = 0;
  }
  if (g_wan_retries >= 3) {
    g_wan_dead_session_id = session_id;
    return;
  }
  if (g_wan_next_retry_ms > 0 && millis() < g_wan_next_retry_ms) return;

  airlift_wan_close(false);
  g_wan_host = host;
  g_wan_port = port;
  g_wan_use_tls = use_tls;
  g_wan_session_id = session_id;

  bool ok = false;
  if (use_tls) {
    g_wan_tls_client.setCACert(WIFEY_ROOT_CA_BUNDLE);
    ok = g_wan_tls_client.connect(host.c_str(), port, 5000);
  } else {
    ok = g_wan_tcp_client.connect(host.c_str(), port, 5000);
  }
  if (!ok) {
    g_wan_retries++;
    g_wan_next_retry_ms = millis() + (unsigned long)(2000 << (g_wan_retries - 1));
    if (g_wan_retries >= 3) g_wan_dead_session_id = session_id;
    return;
  }
  g_wan_connected = true;
  g_wan_authed = false;
  g_wan_rxline = "";
}

static void airlift_service_wan_serial() {
  if (!g_wan_connected) return;
  Client* s = _wan_sock();
  if (!s->connected()) {
    airlift_wan_close(false);
    g_wan_retries++;
    if (g_wan_retries >= 3) {
      g_wan_dead_session_id = g_wan_session_id;
    } else {
      g_wan_next_retry_ms = millis() + (unsigned long)(2000 << (g_wan_retries - 1));
    }
    return;
  }
  while (s->available()) {
    char c = (char)s->read();
    if (c == '\r') continue;
    if (c == '\n') {
      String line = g_wan_rxline;
      g_wan_rxline = "";
      line.trim();
      if (!g_wan_authed) {
        if (line.startsWith("AIRLIFT_WAN_CHALLENGE ")) {
          String nonce = line.substring(22); nonce.trim();
          String sig = airlift_hmac_sha256(g_token, "wan:" + nonce);
          s->print("AIRLIFT_WAN_AUTH " + g_device_id + " " + sig + "\n");
        } else if (line == "AIRLIFT_WAN_OK") {
          g_wan_authed = true;
          g_wan_retries = 0;
          ::Serial.println("[AirLift v5] WAN Serial (Pinggy) connected & authenticated.");
        } else if (line.startsWith("AIRLIFT_WAN_ERR")) {
          airlift_wan_close(true);
          return;
        }
      } else {
        if (line == "AIRLIFT_CMD_CHECK_OTA") {
          g_force_check_now = true;
        } else if (line == "AIRLIFT_PING") {
          s->print("AIRLIFT_PONG " + String(g_applied_build) + "\n");
        } else if (line.startsWith("AIRLIFT_MIGRATE ")) {
          // AIRLIFT_MIGRATE <host> <port> <nonce> <sig>
          int p1 = line.indexOf(' ', 16);
          int p2 = p1 > 0 ? line.indexOf(' ', p1 + 1) : -1;
          int p3 = p2 > 0 ? line.indexOf(' ', p2 + 1) : -1;
          if (p1 > 0 && p2 > 0 && p3 > 0) {
            String nh = line.substring(16, p1);
            uint16_t np = (uint16_t)line.substring(p1 + 1, p2).toInt();
            String nn = line.substring(p2 + 1, p3);
            String ns = line.substring(p3 + 1);
            String exp = airlift_hmac_sha256(g_token, "migrate|" + nh + "|" + String(np) + "|" + nn);
            if (airlift_const_eq(ns, exp) && np > 0) {
              String old_sid = g_wan_session_id;
              airlift_wan_close(false);
              g_wan_retries = 0;
              g_wan_next_retry_ms = 0;
              airlift_wan_try_connect(nh, np, g_wan_use_tls, old_sid + "_m");
              return;
            }
          }
        }
      }
    } else if (g_wan_rxline.length() < 320) {
      g_wan_rxline += c;
    }
  }
}
#endif

// ---- OTA Manifest Fetch, Streaming SHA-256 Flash & Notify ----
#if AIRLIFT_ANY_OTA
static bool airlift_http_get_manifest(const String& url, int& out_build, String& out_dl, String& out_sha256, const char* tier_label = "") {
  if (!url.length() || WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  bool begun = false;
#if AIRLIFT_HAS_TLS
  WiFiClientSecure sc;
  if (url.startsWith("https://")) {
    airlift_sync_time();
    sc.setCACert(WIFEY_ROOT_CA_BUNDLE);
    begun = http.begin(sc, url);
  }
#endif
  if (!begun && url.startsWith("http://")) {
    begun = http.begin(url);
  }
  if (!begun) return false;
  http.setTimeout(url.startsWith("https://") ? 8000 : 3000);
  http.addHeader("Authorization", "Bearer " + g_token);
  int code = http.GET();
  if (code != 200) {
    ::Serial.print(F("[AirLift] Manifest "));
    if (tier_label && tier_label[0]) {
      ::Serial.print(F("["));
      ::Serial.print(tier_label);
      ::Serial.print(F("] "));
    }
    ::Serial.print(F("HTTP "));
    ::Serial.print(code);
    if (code < 0) {
      ::Serial.print(F(" ("));
      ::Serial.print(http.errorToString(code));
      ::Serial.print(F(")"));
#if AIRLIFT_HAS_TLS
      if (url.startsWith("https://")) {
        char tls_err[96] = {0};
        int terr = sc.lastError(tls_err, sizeof(tls_err));
        if (terr != 0 && tls_err[0]) {
          ::Serial.print(F(" TLS: "));
          ::Serial.print(tls_err);
        }
      }
#endif
    }
    ::Serial.println();
    http.end();
    return false;
  }
  String body = http.getString();
  http.end();

  DynamicJsonDocument doc(1024);
  DeserializationError jerr = deserializeJson(doc, body);
  if (jerr) {
    ::Serial.print(F("[AirLift] Manifest JSON error: "));
    ::Serial.println(jerr.c_str());
    return false;
  }
  out_build  = doc["target_build"] | (doc["version"] | 0);
  out_dl     = String((const char*)(doc["download_url"] | (doc["firmware_url"] | "")));
  out_sha256 = String((const char*)(doc["sha256"] | ""));

#if AIRLIFT_ENABLE_WAN_SERIAL
  JsonObject ws = doc["wan_session"];
  if (!ws.isNull()) {
    String wh = String((const char*)(ws["host"] | ""));
    uint16_t wp = (uint16_t)(ws["port"] | 0);
    bool wtls = ws["tls"] | true;
    String wsid = String((const char*)(ws["session_id"] | ""));
    if (wh.length() && wp > 0 && wsid.length()) {
      airlift_wan_try_connect(wh, wp, wtls, wsid);
    }
  }
#endif
  return out_build > 0 && out_dl.length() > 0;
}

static bool airlift_flash_with_sha256(const String& url, int target_build, const String& expected_sha256) {
  airlift_led_pattern(2, 120, 120); // Update available double-blink
  HTTPClient http;
  bool begun = false;
#if AIRLIFT_HAS_TLS
  WiFiClientSecure sc;
  if (url.startsWith("https://")) {
    airlift_sync_time();
    sc.setCACert(WIFEY_ROOT_CA_BUNDLE);
    begun = http.begin(sc, url);
  }
#endif
  if (!begun && url.startsWith("http://")) {
    begun = http.begin(url);
  }
  if (!begun) {
    ::Serial.println(F("[AirLift] OTA begin failed (HTTP client init)."));
    airlift_led_pattern(5, 70, 70); return false;
  }
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.setTimeout(30000);
  http.addHeader("Authorization", "Bearer " + g_token);

  int code = http.GET();
  if (code != 200) {
    ::Serial.print(F("[AirLift] OTA download HTTP "));
    ::Serial.print(code);
    if (code < 0) {
      ::Serial.print(F(" ("));
      ::Serial.print(http.errorToString(code));
      ::Serial.print(F(")"));
#if AIRLIFT_HAS_TLS
      if (url.startsWith("https://")) {
        char tls_err[96] = {0};
        int terr = sc.lastError(tls_err, sizeof(tls_err));
        if (terr != 0 && tls_err[0]) {
          ::Serial.print(F(" TLS: "));
          ::Serial.print(tls_err);
        }
      }
#endif
    }
    ::Serial.println();
    http.end(); airlift_led_pattern(5, 70, 70); return false;
  }
  int total = http.getSize();
  if (total <= 0) {
    ::Serial.print(F("[AirLift] OTA invalid content length: "));
    ::Serial.println(total);
    http.end(); airlift_led_pattern(5, 70, 70); return false;
  }
  if (!Update.begin((size_t)total)) {
    ::Serial.print(F("[AirLift] OTA Update.begin failed (size="));
    ::Serial.print(total);
    ::Serial.print(F("): "));
    ::Serial.println(Update.errorString());
    http.end(); airlift_led_pattern(5, 70, 70); return false;
  }

  WiFiClient* stream = http.getStreamPtr();
  mbedtls_sha256_context sctx;
  mbedtls_sha256_init(&sctx);
  AIRLIFT_SHA256_STARTS(&sctx);

  // Safe for 100% Max RAM mode: keep stack footprint <= 1024 bytes
  uint8_t buf[1024];
  size_t written = 0;
  int next_pct = 25;
  unsigned long last_data = millis();
  unsigned long last_flicker = 0;
  bool led_on = false;
  while (written < (size_t)total) {
    size_t avail = stream->available();
    if (avail) {
      size_t rd = stream->readBytes(buf, avail > sizeof(buf) ? sizeof(buf) : avail);
      if (rd > 0) {
        if (Update.write(buf, rd) != rd) {
          ::Serial.print(F("[AirLift] OTA write error at "));
          ::Serial.print(written);
          ::Serial.print(F("/"));
          ::Serial.print(total);
          ::Serial.print(F(" bytes: "));
          ::Serial.println(Update.errorString());
          Update.abort(); mbedtls_sha256_free(&sctx); http.end();
          airlift_led_pattern(5, 70, 70); return false;
        }
        AIRLIFT_SHA256_UPDATE(&sctx, buf, rd);
        written += rd;
        last_data = millis();
        int pct = (int)((written * 100ULL) / (size_t)total);
        if (pct >= next_pct && next_pct < 100) {
          ::Serial.print(F("[AirLift] OTA download: "));
          ::Serial.print(next_pct);
          ::Serial.print(F("% ("));
          ::Serial.print(written / 1024);
          ::Serial.print(F("/"));
          ::Serial.print(total / 1024);
          ::Serial.println(F(" KB)"));
          next_pct += 25;
        }
        if (millis() - last_flicker >= 80) {
          last_flicker = millis();
          airlift_led_write(led_on = !led_on);
        }
      }
    } else if (millis() - last_data > 20000) {
      ::Serial.print(F("[AirLift] OTA read stall timeout at "));
      ::Serial.print(written);
      ::Serial.print(F("/"));
      ::Serial.print(total);
      ::Serial.println(F(" bytes"));
      Update.abort(); mbedtls_sha256_free(&sctx); http.end();
      airlift_led_pattern(5, 70, 70); return false;
    } else {
      delay(5);
    }
    yield();
  }
  http.end();

  ::Serial.print(F("[AirLift] OTA download: 100% ("));
  ::Serial.print(written / 1024);
  ::Serial.print(F("/"));
  ::Serial.print(total / 1024);
  ::Serial.println(F(" KB)"));

  uint8_t digest[32];
  AIRLIFT_SHA256_FINISH(&sctx, digest);
  mbedtls_sha256_free(&sctx);
  String actual_sha = _airlift_hex(digest, 32);

  if (expected_sha256.length() == 64 && !airlift_const_eq(actual_sha, expected_sha256)) {
    ::Serial.println(F("[AirLift] OTA SHA-256 mismatch — aborting flash."));
    Update.abort();
    airlift_led_pattern(5, 70, 70);
    return false;
  }
  if (!Update.end(true)) {
    ::Serial.print(F("[AirLift] OTA Update.end failed: "));
    ::Serial.println(Update.errorString());
    airlift_led_pattern(5, 70, 70);
    return false;
  }

  g_prefs.putInt("pending_build", target_build);
  g_prefs.putUChar("ota_due", 0);
  g_rtc_ota_due = 0;
  airlift_led_write(false);
  ESP.restart();
  return true;
}

static void _airlift_post_notify(const String& notify_url, const String& payload) {
  HTTPClient http;
  bool begun = false;
#if AIRLIFT_HAS_TLS
  WiFiClientSecure sc;
  if (notify_url.startsWith("https://")) {
    airlift_sync_time();
    sc.setCACert(WIFEY_ROOT_CA_BUNDLE);
    begun = http.begin(sc, notify_url);
  }
#endif
  if (!begun && notify_url.startsWith("http://")) {
    begun = http.begin(notify_url);
  }
  if (!begun) return;
  http.setTimeout(5000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", "Bearer " + g_token);
  http.POST(payload);
  http.end();
}

static void airlift_notify_boot_success() {
  if (g_boot_confirmed) return;
  if (g_pending_build > 0) {
    esp_ota_mark_app_valid_cancel_rollback();
    int done_build = g_pending_build;
    g_applied_build = done_build;
    g_pending_build = 0;
    g_prefs.putInt("applied_build", g_applied_build);
    g_prefs.putInt("pending_build", 0);
    airlift_led_pattern(3, 350, 200); // Post-reboot update verified success

    String payload = "{\"device_id\":\"" + g_device_id + "\",\"new_build\":" + String(done_build) + ",\"status\":\"ok\"}";
#if AIRLIFT_ENABLE_LAN
    if (g_api_base.length()) _airlift_post_notify(g_api_base + "/api/device/notify_flash", payload);
#endif
#if AIRLIFT_ENABLE_CLOUD || AIRLIFT_ENABLE_WAN_SERIAL
    String c_base_src = g_cloud_global.length() ? g_cloud_global : g_cloud_fl;
    if (c_base_src.length()) {
      int u_idx = c_base_src.indexOf("/users/");
      if (u_idx > 0) {
        int next_s = c_base_src.indexOf('/', u_idx + 7);
        int next_s2 = next_s > 0 ? c_base_src.indexOf('/', next_s + 1) : -1;
        if (next_s2 > 0) {
          String base_slot_url = c_base_src.substring(0, next_s2);
          _airlift_post_notify(base_slot_url + "/api/device/notify_flash", payload);
        }
      }
    }
#endif
  }
  g_boot_confirmed = true;
}

static bool airlift_check_ota(const String& server_override = "") {
  if (WiFi.status() != WL_CONNECTED) return false;
  int current_ref = g_applied_build > 0 ? g_applied_build : AIRLIFT_CURRENT_BUILD;
  String urls[4];
  const char* url_labels[4];
  int url_count = 0;

#if AIRLIFT_ENABLE_LAN
  String lan_base = server_override.length() ? server_override : g_api_base;
  if (lan_base.startsWith("http://") || lan_base.startsWith("https://")) {
    url_labels[url_count] = "LAN";
    urls[url_count++] = lan_base + "/api/manifest?fleet=" + g_fleet + "&device=" + g_device_id + "&build=" + String(current_ref);
  }
#endif
#if AIRLIFT_ENABLE_CLOUD || AIRLIFT_ENABLE_WAN_SERIAL
  // Strict order guarantees tie-breaker priority: All Nodes (global) > Fleet > Node
  if (g_cloud_global.length()) { url_labels[url_count] = "All Nodes"; urls[url_count++] = g_cloud_global; }
  if (g_cloud_fl.length())     { url_labels[url_count] = "Fleet";     urls[url_count++] = g_cloud_fl; }
  if (g_cloud_dev.length())    { url_labels[url_count] = "Node";      urls[url_count++] = g_cloud_dev; }
#endif

  int best_tb = current_ref;
  String best_dl, best_sha;
  bool got_manifest = false;

  for (int i = 0; i < url_count; ++i) {
    int tb = 0;
    String dl, sha;
    if (airlift_http_get_manifest(urls[i], tb, dl, sha, url_labels[i])) {
      got_manifest = true;
      ::Serial.print(F("[AirLift] Manifest ["));
      ::Serial.print(url_labels[i]);
      ::Serial.print(F("] build #"));
      ::Serial.print(tb);
      ::Serial.print(F(" (current #"));
      ::Serial.print(current_ref);
      ::Serial.println(F(")"));
      if (tb > best_tb) {
        best_tb = tb;
        best_dl = dl;
        best_sha = sha;
      }
    }
  }
  if (best_tb > current_ref) {
    ::Serial.print(F("[AirLift] Starting OTA update to build #"));
    ::Serial.print(best_tb);
    ::Serial.println(F("..."));
    airlift_flash_with_sha256(best_dl, best_tb, best_sha);
    return true;
  }
  if (got_manifest) {
    ::Serial.println(F("[AirLift] Already up to date."));
  }
  return false;
}
#else
static inline void airlift_notify_boot_success() { g_boot_confirmed = true; }
static inline bool airlift_check_ota(const String& = "") { return false; }
#endif

// ---- Hashed UDP :53535 Beacon & HMAC Nudge Receiver ----
#if AIRLIFT_ENABLE_LAN
static void airlift_send_beacon() {
  if (WiFi.status() != WL_CONNECTED || !g_token.length()) return;
  String th = airlift_sha256_str("beacon:" + g_token);
  int tcp_p = 0;
#if AIRLIFT_ENABLE_LAN_SERIAL
  tcp_p = AIRLIFT_WSERIAL_PORT;
#endif
  String payload = "{\"v\":5,\"device_id\":\"" + g_device_id +
                   "\",\"token_hash\":\"" + th +
                   "\",\"ip\":\"" + WiFi.localIP().toString() +
                   "\",\"build\":" + String(g_applied_build) +
                   ",\"tcp\":" + String(tcp_p) + "}";
  g_udp.beginPacket(IPAddress(255, 255, 255, 255), AIRLIFT_UDP_PORT);
  g_udp.write((const uint8_t*)payload.c_str(), payload.length());
  g_udp.endPacket();
}

static void airlift_handle_udp() {
  int pkt_size = g_udp.parsePacket();
  if (pkt_size <= 0) return;
  char raw[512];
  int len = g_udp.read(raw, sizeof(raw) - 1);
  if (len <= 0) return;
  raw[len] = '\0';

  StaticJsonDocument<512> doc;
  if (deserializeJson(doc, raw)) return;
  int ver = doc["v"] | 0;
  String cmd = String((const char*)(doc["cmd"] | ""));
  if ((ver != 4 && ver != 5) || cmd != "check_update") return;

  String dev_id = String((const char*)(doc["device_id"] | ""));
  String server = String((const char*)(doc["server"] | ""));
  String nonce  = String((const char*)(doc["nonce"] | ""));
  String sig    = String((const char*)(doc["sig"] | ""));

  if (dev_id != g_device_id) return;
  if (!airlift_is_private_lan_server(server)) return;
  if (airlift_nonce_seen_or_record(nonce)) return;

  String expected_sig = airlift_hmac_sha256(g_token, "check_update|" + dev_id + "|" + server + "|" + nonce);
  if (!airlift_const_eq(sig, expected_sig)) return;

  airlift_check_ota(server);
}
#endif

// ---- Offline Core 0 One-Shot Check Task (Dual-Core ESP32 Instant Boot) ----
#if AIRLIFT_OFFLINE_PROJECT && AIRLIFT_INSTANT_BOOT && defined(portNUM_PROCESSORS) && (portNUM_PROCESSORS > 1)
static void _airlift_bg_ota_task(void*) {
  if (airlift_wifi_connect_fast()) {
#if AIRLIFT_ENABLE_LAN
    g_udp.begin(AIRLIFT_UDP_PORT);
    airlift_send_beacon();
#endif
    airlift_notify_boot_success();
    airlift_check_ota("");
#if AIRLIFT_ENABLE_WAN_SERIAL
    // Give outbound Pinggy serial a brief chance if active
    unsigned long wait_t0 = millis();
    while (g_wan_connected && millis() - wait_t0 < 30000) {
      airlift_service_wan_serial();
      delay(20);
    }
#endif
  }
  airlift_wifi_shutdown_clean();
  g_bg_check_running = false;
  vTaskDelete(NULL);
}

static void airlift_start_offline_instant_check() {
  if (g_bg_check_running) return;
  g_bg_check_running = true;
  xTaskCreatePinnedToCore(_airlift_bg_ota_task, "al_ota", 12288, NULL, 1, NULL, 0);
}
#endif

static void airlift_run_sync_check_and_shutdown() {
  if (airlift_wifi_connect_fast()) {
#if AIRLIFT_ENABLE_LAN
    g_udp.begin(AIRLIFT_UDP_PORT);
    airlift_send_beacon();
#endif
    airlift_notify_boot_success();
    airlift_check_ota("");
  }
  airlift_wifi_shutdown_clean();
}

static void airlift_ota_tick() {
  if (g_force_check_now) {
    g_force_check_now = false;
#if AIRLIFT_OFFLINE_PROJECT && AIRLIFT_INSTANT_BOOT && defined(portNUM_PROCESSORS) && (portNUM_PROCESSORS > 1)
    airlift_start_offline_instant_check();
#else
    if (!g_wifi_active) airlift_wifi_connect_fast();
    airlift_notify_boot_success();
    airlift_check_ota("");
#if AIRLIFT_OFFLINE_PROJECT
    airlift_wifi_shutdown_clean();
#endif
#endif
  }

#if AIRLIFT_PING_ENABLED
  uint64_t now_sec = airlift_total_sec();
  if (AIRLIFT_PING_INTERVAL_SEC > 0 && (now_sec - g_last_poll_sec) >= AIRLIFT_PING_INTERVAL_SEC) {
    g_last_poll_sec = now_sec;
#if AIRLIFT_OFFLINE_PROJECT && !AIRLIFT_INSTANT_BOOT
    // 100% Max RAM mode: reboot cleanly so check runs at fresh-boot peak heap
    g_rtc_ota_due = 1;
    g_prefs.putUChar("ota_due", 1);
    ESP.restart();
#elif AIRLIFT_OFFLINE_PROJECT && AIRLIFT_INSTANT_BOOT && defined(portNUM_PROCESSORS) && (portNUM_PROCESSORS > 1)
    airlift_start_offline_instant_check();
#else
    if (WiFi.status() == WL_CONNECTED) airlift_check_ota("");
#endif
  }
#endif

#if AIRLIFT_ENABLE_LAN
  if (g_wifi_active && WiFi.status() == WL_CONNECTED) {
    airlift_handle_udp();
    unsigned long now_ms = millis();
    if (now_ms - g_last_beacon_ms >= 5000) {
      g_last_beacon_ms = now_ms;
      airlift_send_beacon();
    }
  }
#endif
#if AIRLIFT_ENABLE_LAN_SERIAL
  if (g_wifi_active && WiFi.status() == WL_CONNECTED) airlift_service_wserial();
#endif
#if AIRLIFT_ENABLE_WAN_SERIAL
  if (g_wifi_active && WiFi.status() == WL_CONNECTED) airlift_service_wan_serial();
#endif
}

static void smartDelay(unsigned long ms) {
  unsigned long start = millis();
  while (millis() - start < ms) {
    airlift_ota_tick();
    delay(10);
  }
}

// ---- User Helper Object: AirLift.checkNow() / AirLift.deepSleep(sec) / AirLift.isWifiActive() ----
struct AirLiftHelper {
  void checkNow() { g_force_check_now = true; airlift_ota_tick(); }
  bool isWifiActive() const { return g_wifi_active && (WiFi.status() == WL_CONNECTED); }
  void deepSleep(uint64_t seconds) {
    g_rtc_magic = AIRLIFT_RTC_MAGIC;
    g_rtc_elapsed_sec = airlift_total_sec() + seconds;
    airlift_wifi_shutdown_clean();
    ::Serial.flush();
    esp_sleep_enable_timer_wakeup(seconds * 1000000ULL);
    esp_deep_sleep_start();
  }
};
static AirLiftHelper AirLift;

// ---- User global code ----
{USER_GLOBALS}

// Mirror Serial output ONLY when LAN or WAN Serial is compiled in
#if AIRLIFT_HAS_SERIAL_TEE
#define Serial g_airlift_serial
#endif

void setup() {
  ::Serial.begin(115200);
  airlift_load_prefs();
  airlift_led_init();

  bool btn_forced = airlift_boot_button_held();
  bool is_timer_wake = (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_TIMER);
  bool should_skip_wifi = false;

#if AIRLIFT_DEEP_SLEEP
  if (is_timer_wake && !btn_forced && !g_rtc_ota_due) {
#if AIRLIFT_PING_ENABLED
    if (airlift_total_sec() < AIRLIFT_PING_INTERVAL_SEC) {
      should_skip_wifi = true;
    }
#else
    should_skip_wifi = true;
#endif
  }
#endif

  if (btn_forced || g_rtc_ota_due) {
    should_skip_wifi = false;
    g_rtc_ota_due = 0;
    g_prefs.putUChar("ota_due", 0);
  }

  if (!should_skip_wifi) {
#if AIRLIFT_OFFLINE_PROJECT
    g_rtc_elapsed_sec = 0;
    g_last_poll_sec = airlift_total_sec();
#if AIRLIFT_INSTANT_BOOT && defined(portNUM_PROCESSORS) && (portNUM_PROCESSORS > 1)
    airlift_start_offline_instant_check();
#else
    airlift_run_sync_check_and_shutdown();
#endif
#else
    if (airlift_wifi_connect_fast()) {
#if AIRLIFT_ENABLE_LAN
      g_udp.begin(AIRLIFT_UDP_PORT);
      airlift_send_beacon();
#endif
#if AIRLIFT_ENABLE_LAN_SERIAL
      g_wserver.begin();
#endif
      airlift_notify_boot_success();
      airlift_check_ota("");
    }
    if (AIRLIFT_NET_MODE == 2) {
      WiFi.mode(WIFI_AP);
    }
    g_last_poll_sec = airlift_total_sec();
#endif
  }

  {USER_SETUP}
}

void loop() {
  airlift_ota_tick();
  {USER_LOOP}
}
'''

ESP8266_CPP_TEMPLATE = r'''// =====================================================================
//  AirLift Studio v5 — Modular ESP8266 Pull-OTA Runtime (Compile-Time #if)
// =====================================================================
#define AIRLIFT_OFFLINE_PROJECT    {AIRLIFT_OFFLINE_PROJECT}
#define AIRLIFT_INSTANT_BOOT       {AIRLIFT_INSTANT_BOOT}
#define AIRLIFT_PING_ENABLED       {AIRLIFT_PING_ENABLED}
#define AIRLIFT_PING_INTERVAL_SEC  {AIRLIFT_PING_INTERVAL_SEC}ULL
#define AIRLIFT_DEEP_SLEEP         {AIRLIFT_DEEP_SLEEP}
#define AIRLIFT_ENABLE_LAN         {AIRLIFT_ENABLE_LAN}
#define AIRLIFT_ENABLE_CLOUD       {AIRLIFT_ENABLE_CLOUD}
#define AIRLIFT_ENABLE_LAN_SERIAL  {AIRLIFT_ENABLE_LAN_SERIAL}
#define AIRLIFT_ENABLE_WAN_SERIAL  {AIRLIFT_ENABLE_WAN_SERIAL}
#define AIRLIFT_LED_ENABLED        {AIRLIFT_LED_ENABLED}
#define AIRLIFT_LED_PIN            {AIRLIFT_LED_PIN}
#define AIRLIFT_LED_ACTIVE_LOW     {AIRLIFT_LED_ACTIVE_LOW}
#define AIRLIFT_LED_USE_RGB        {AIRLIFT_LED_USE_RGB}
#define AIRLIFT_BOOT_BTN_PIN       {AIRLIFT_BOOT_BTN_PIN}

#define AIRLIFT_HAS_TLS            (AIRLIFT_ENABLE_CLOUD || AIRLIFT_ENABLE_WAN_SERIAL)
#define AIRLIFT_HAS_SERIAL_TEE     (AIRLIFT_ENABLE_LAN_SERIAL || AIRLIFT_ENABLE_WAN_SERIAL)
#define AIRLIFT_ANY_OTA            (AIRLIFT_ENABLE_LAN || AIRLIFT_ENABLE_CLOUD || AIRLIFT_ENABLE_WAN_SERIAL)

#include <Arduino.h>
#include <ESP8266WiFi.h>
#if AIRLIFT_ENABLE_LAN
#include <WiFiUdp.h>
#endif
#if AIRLIFT_HAS_TLS
#include <WiFiClientSecureBearSSL.h>
#include <time.h>
#endif
#if AIRLIFT_ANY_OTA
#include <ESP8266HTTPClient.h>
#include <Updater.h>
#include <ArduinoJson.h>
#include <bearssl/bearssl_hash.h>
#endif
#include <EEPROM.h>
#include <user_interface.h>

// ---- User-supplied top-level includes ----
{USER_INCLUDES}

static const char*    AIRLIFT_CFG_SSID          = "{WIFI_SSID}";
static const char*    AIRLIFT_CFG_PASS          = "{WIFI_PASS}";
static const int      AIRLIFT_UPDATE_WIFI       = {UPDATE_WIFI};
static const char*    AIRLIFT_CFG_API_BASE      = "{API_BASE_URL}";
static const char*    AIRLIFT_CFG_CLOUD_GLOBAL  = "{CLOUD_GLOBAL_MANIFEST_URL}";
static const char*    AIRLIFT_CFG_CLOUD_FL      = "{CLOUD_MANIFEST_URL}";
static const char*    AIRLIFT_CFG_CLOUD_DEV     = "{CLOUD_DEVICE_MANIFEST_URL}";
static const char*    AIRLIFT_CFG_FLEET         = "{FLEET_ID}";
static const char*    AIRLIFT_CFG_DEVICE        = "{DEVICE_ID}";
static const char*    AIRLIFT_CFG_TOKEN         = "{DEVICE_TOKEN}";
static const int      AIRLIFT_FORCE_IDENTITY    = {FORCE_IDENTITY};
static const int      AIRLIFT_CURRENT_BUILD     = {CURRENT_BUILD};
static const int      AIRLIFT_NET_MODE          = {NET_MODE};
static const int      AIRLIFT_AP_WINDOW_MIN     = {AP_WINDOW_MIN};
static const int      AIRLIFT_WIFI_ATTEMPTS     = {WIFI_ATTEMPTS};
#if AIRLIFT_ENABLE_LAN
static const uint16_t AIRLIFT_UDP_PORT          = 53535;
#endif
#if AIRLIFT_ENABLE_LAN_SERIAL
static const uint16_t AIRLIFT_WSERIAL_PORT      = 2323;
#endif

#if AIRLIFT_HAS_TLS
static const char WIFEY_ROOT_CA_BUNDLE[] PROGMEM = R"PEM(
// GTS Root R4
-----BEGIN CERTIFICATE-----
MIICCTCCAY6gAwIBAgINAgPlwGjvYxqccpBQUjAKBggqhkjOPQQDAzBHMQswCQYD
VQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEUMBIG
A1UEAxMLR1RTIFJvb3QgUjQwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAwMDAw
WjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2Vz
IExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjQwdjAQBgcqhkjOPQIBBgUrgQQAIgNi
AATzdHOnaItgrkO4NcWBMHtLSZ37wWHO5t5GvWvVYRg1rkDdc/eJkTBa6zzuhXyi
QHY7qca4R9gq55KRanPpsXI5nymfopjTX15YhmUPoYRlBtHci8nHc8iMai/lxKvR
HYqjQjBAMA4GA1UdDwEB/wQEAwIBhjAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQW
BBSATNbrdP9JNqPV2Py1PsVq8JQdjDAKBggqhkjOPQQDAwNpADBmAjEA6ED/g94D
9J+uHXqnLrmvT/aDHQ4thQEd0dlq7A/Cr8deVl5c1RxYIigL9zC2L7F8AjEA8GE8
p/SgguMh1YQdc4acLa/KNJvxn7kjNuK8YAOdgLOaVsjh4rsUecrNIdSUtUlD
-----END CERTIFICATE-----

// ISRG Root X1
-----BEGIN CERTIFICATE-----
MIIFazCCA1OgAwIBAgIRAIIQz7DSQONZRGPgu2OCiwAwDQYJKoZIhvcNAQELBQAw
TzELMAkGA1UEBhMCVVMxKTAnBgNVBAoTIEludGVybmV0IFNlY3VyaXR5IFJlc2Vh
cmNoIEdyb3VwMRUwEwYDVQQDEwxJU1JHIFJvb3QgWDEwHhcNMTUwNjA0MTEwNDM4
WhcNMzUwNjA0MTEwNDM4WjBPMQswCQYDVQQGEwJVUzEpMCcGA1UEChMgSW50ZXJu
ZXQgU2VjdXJpdHkgUmVzZWFyY2ggR3JvdXAxFTATBgNVBAMTDElTUkcgUm9vdCBY
MTCCAiIwDQYJKoZIhvcNAQEBBQADggIPADCCAgoCggIBAK3oJHP0FDfzm54rVygc
h77ct984kIxuPOZXoHj3dcKi/vVqbvYATyjb3miGbESTtrFj/RQSa78f0uoxmyF+
0TM8ukj13Xnfs7j/EvEhmkvBioZxaUpmZmyPfjxwv60pIgbz5MDmgK7iS4+3mX6U
A5/TR5d8mUgjU+g4rk8Kb4Mu0UlXjIB0ttov0DiNewNwIRt18jA8+o+u3dpjq+sW
T8KOEUt+zwvo/7V3LvSye0rgTBIlDHCNAymg4VMk7BPZ7hm/ELNKjD+Jo2FR3qyH
B5T0Y3HsLuJvW5iB4YlcNHlsdu87kGJ55tukmi8mxdAQ4Q7e2RCOFvu396j3x+UC
B5iPNgiV5+I3lg02dZ77DnKxHZu8A/lJBdiB3QW0KtZB6awBdpUKD9jf1b0SHzUv
KBds0pjBqAlkd25HN7rOrFleaJ1/ctaJxQZBKT5ZPt0m9STJEadao0xAH0ahmbWn
OlFuhjuefXKnEgV4We0+UXgVCwOPjdAvBbI+e0ocS3MFEvzG6uBQE3xDk3SzynTn
jh8BCNAw1FtxNrQHusEwMFxIt4I7mKZ9YIqioymCzLq9gwQbooMDQaHWBfEbwrbw
qHyGO0aoSCqI3Haadr8faqU9GY/rOPNk3sgrDQoo//fb4hVC1CLQJ13hef4Y53CI
rU7m2Ys6xt0nUW7/vGT1M0NPAgMBAAGjQjBAMA4GA1UdDwEB/wQEAwIBBjAPBgNV
HRMBAf8EBTADAQH/MB0GA1UdDgQWBBR5tFnme7bl5AFzgAiIyBpY9umbbjANBgkq
hkiG9w0BAQsFAAOCAgEAVR9YqbyyqFDQDLHYGmkgJykIrGF1XIpu+ILlaS/V9lZL
ubhzEFnTIZd+50xx+7LSYK05qAvqFyFWhfFQDlnrzuBZ6brJFe+GnY+EgPbk6ZGQ
3BebYhtF8GaV0nxvwuo77x/Py9auJ/GpsMiu/X1+mvoiBOv/2X/qkSsisRcOj/KK
NFtY2PwByVS5uCbMiogziUwthDyC3+6WVwW6LLv3xLfHTjuCvjHIInNzktHCgKQ5
ORAzI4JMPJ+GslWYHb4phowim57iaztXOoJwTdwJx4nLCgdNbOhdjsnvzqvHu7Ur
TkXWStAmzOVyyghqpZXjFaH3pO3JLF+l+/+sKAIuvtd7u+Nxe5AW0wdeRlN8NwdC
jNPElpzVmbUq4JUagEiuTDkHzsxHpFKVK7q4+63SM1N95R1NbdWhscdCb+ZAJzVc
oyi3B43njTOQ5yOf+1CceWxG1bQVs5ZufpsMljq4Ui0/1lvh+wjChP4kqKOJ2qxq
4RgqsahDYVvTH9w7jXbyLeiNdd8XM2w9U/t7y0Ff/9yi0GE44Za4rF2LN9d11TPA
mRGunUHBcnWEvgJBQl9nJEiU0Zsnvgc/ubhPgXRR4Xq37Z0j4r7g1SgEEzwxA57d
emyPxgcYxn/eR44/KJ4EBs+lVDR3veyJm+kXQ99b21/+jh5Xos1AnX5iItreGCc=
-----END CERTIFICATE-----

// DigiCert Global Root G2
-----BEGIN CERTIFICATE-----
MIIDjjCCAnagAwIBAgIQAzrx5qcRqaC7KGSxHQn65TANBgkqhkiG9w0BAQsFADBh
MQswCQYDVQQGEwJVUzEVMBMGA1UEChMMRGlnaUNlcnQgSW5jMRkwFwYDVQQLExB3
d3cuZGlnaWNlcnQuY29tMSAwHgYDVQQDExdEaWdpQ2VydCBHbG9iYWwgUm9vdCBH
MjAeFw0xMzA4MDExMjAwMDBaFw0zODAxMTUxMjAwMDBaMGExCzAJBgNVBAYTAlVT
MRUwEwYDVQQKEwxEaWdpQ2VydCBJbmMxGTAXBgNVBAsTEHd3dy5kaWdpY2VydC5j
b20xIDAeBgNVBAMTF0RpZ2lDZXJ0IEdsb2JhbCBSb290IEcyMIIBIjANBgkqhkiG
9w0BAQEFAAOCAQ8AMIIBCgKCAQEAuzfNNNx7a8myaJCtSnX/RrohCgiN9RlUyfuI
2/Ou8jqJkTx65qsGGmvPrC3oXgkkRLpimn7Wo6h+4FR1IAWsULecYxpsMNzaHxmx
1x7e/dfgy5SDN67sH0NO3Xss0r0upS/kqbitOtSZpLYl6ZtrAGCSYP9PIUkY92eQ
q2EGnI/yuum06ZIya7XzV+hdG82MHauVBJVJ8zUtluNJbd134/tJS7SsVQepj5Wz
tCO7TG1F8PapspUwtP1MVYwnSlcUfIKdzXOS0xZKBgyMUNGPHgm+F6HmIcr9g+UQ
vIOlCsRnKPZzFBQ9RnbDhxSJITRNrw9FDKZJobq7nMWxM4MphQIDAQABo0IwQDAP
BgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIBhjAdBgNVHQ4EFgQUTiJUIBiV
5uNu5g/6+rkS7QYXjzkwDQYJKoZIhvcNAQELBQADggEBAGBnKJRvDkhj6zHd6mcY
1Yl9PMWLSn/pvtsrF9+wX3N3KjITOYFnQoQj8kVnNeyIv/iPsGEMNKSuIEyExtv4
NeF22d+mQrvHRAiGfzZ0JFrabA0UWTW98kndth/Jsw1HKj2ZL7tcu7XUIOGZX1NG
Fdtom/DzMNU+MeKNhJ7jitralj41E6Vf8PlwUHBHQRFXGU7Aj64GxJUTFy8bJZ91
8rGOmaFvE7FBcf6IKshPECBV1/MUReXgRPTqh5Uykw7+U0b6LJ3/iyK5S9kJRaTe
pLiaWN0bfVKfjllDiIGknibVb63dDcY3fe0Dkhvld1927jyNxF1WW6LZZm6zNTfl
MrY=
-----END CERTIFICATE-----
)PEM";
static BearSSL::X509List g_root_cas(WIFEY_ROOT_CA_BUNDLE);
#endif

struct AirLiftEepromV5 {
  uint32_t magic;
  char     wifi_ssid[33];
  char     wifi_pass[65];
  char     fleet_id[33];
  char     device_id[33];
  char     device_token[33];
  char     api_base[128];
  char     cloud_global[192];
  char     cloud_fl[192];
  char     cloud_dev[192];
  int32_t  applied_build;
  int32_t  pending_build;
  uint8_t  wifi_bssid[6];
  uint8_t  wifi_ch;
  uint8_t  ota_due;
  uint32_t checksum;
};
static const uint32_t AIRLIFT_EE_MAGIC = 0x414C3531UL; // "AL51"
static AirLiftEepromV5 g_ee;

struct AirLiftRtcV5 {
  uint32_t magic;
  uint64_t elapsed_sec;
  uint32_t ota_due;
};
static AirLiftRtcV5 g_rtc;

static bool        g_boot_confirmed = false;
static bool        g_wifi_active = false;
static bool        g_force_check_now = false;
static uint64_t    g_ms_accum = 0;
static uint32_t    g_last_ms = 0;
static uint64_t    g_last_poll_sec = 0;
static unsigned long g_last_beacon_ms = 0;
#if AIRLIFT_HAS_TLS
static bool        g_time_synced = false;
#endif
#if AIRLIFT_ENABLE_LAN
static WiFiUDP     g_udp;
static String      g_seen_nonces[8];
static int         g_nonce_idx = 0;
#endif
#if AIRLIFT_ENABLE_LAN_SERIAL
static WiFiServer  g_wserver(AIRLIFT_WSERIAL_PORT);
static WiFiClient  g_wclient;
static bool        g_wclient_authed = false;
static bool        g_wclient_waiting = false;
static String      g_wclient_nonce = "";
static unsigned long g_wclient_connect_ms = 0;
static String      g_wclient_rxline = "";
#endif
#if AIRLIFT_ENABLE_WAN_SERIAL
static BearSSL::WiFiClientSecure g_wan_tls_client;
static WiFiClient                g_wan_tcp_client;
static bool                      g_wan_use_tls = false;
static bool                      g_wan_connected = false;
static bool                      g_wan_authed = false;
static String                    g_wan_session_id = "";
static String                    g_wan_dead_session_id = "";
static int                       g_wan_retries = 0;
static unsigned long             g_wan_next_retry_ms = 0;
static String                    g_wan_rxline = "";
#endif

static uint64_t airlift_uptime_sec() {
  uint32_t now = millis();
  g_ms_accum += (uint32_t)(now - g_last_ms);
  g_last_ms = now;
  return g_ms_accum / 1000ULL;
}

static uint64_t airlift_total_sec() {
  return g_rtc.elapsed_sec + airlift_uptime_sec();
}

static void airlift_rtc_save() {
  g_rtc.magic = AIRLIFT_EE_MAGIC;
  system_rtc_mem_write(64, &g_rtc, sizeof(g_rtc));
}

static void airlift_rtc_load() {
  if (!system_rtc_mem_read(64, &g_rtc, sizeof(g_rtc)) || g_rtc.magic != AIRLIFT_EE_MAGIC) {
    g_rtc.magic = AIRLIFT_EE_MAGIC;
    g_rtc.elapsed_sec = 0;
    g_rtc.ota_due = g_ee.ota_due;
  }
}

#if AIRLIFT_LED_ENABLED
static void airlift_led_write(bool on) {
#if AIRLIFT_LED_PIN >= 0
  digitalWrite(AIRLIFT_LED_PIN, AIRLIFT_LED_ACTIVE_LOW ? (on ? LOW : HIGH) : (on ? HIGH : LOW));
#elif defined(LED_BUILTIN)
  digitalWrite(LED_BUILTIN, AIRLIFT_LED_ACTIVE_LOW ? (on ? LOW : HIGH) : (on ? HIGH : LOW));
#else
  (void)on;
#endif
}
static void airlift_led_init() {
#if AIRLIFT_LED_PIN >= 0
  pinMode(AIRLIFT_LED_PIN, OUTPUT);
  airlift_led_write(false);
#elif defined(LED_BUILTIN)
  pinMode(LED_BUILTIN, OUTPUT);
  airlift_led_write(false);
#endif
}
static void airlift_led_release() {
  airlift_led_write(false);
#if AIRLIFT_LED_PIN >= 0
  pinMode(AIRLIFT_LED_PIN, INPUT);
#elif defined(LED_BUILTIN)
  pinMode(LED_BUILTIN, INPUT);
#endif
}
static void airlift_led_pattern(int count, int on_ms, int off_ms) {
  for (int i = 0; i < count; i++) {
    airlift_led_write(true); delay(on_ms);
    airlift_led_write(false); if (i + 1 < count) delay(off_ms);
  }
}
static void airlift_led_connected() {
  airlift_led_write(true); delay(1200); airlift_led_write(false);
}
#else
static inline void airlift_led_write(bool) {}
static inline void airlift_led_init() {}
static inline void airlift_led_release() {}
static inline void airlift_led_pattern(int, int, int) {}
static inline void airlift_led_connected() {}
#endif

static uint32_t airlift_fnv1a(const uint8_t* data, size_t len) {
  uint32_t h = 2166136261UL;
  for (size_t i = 0; i < len; ++i) { h ^= data[i]; h *= 16777619UL; }
  return h;
}

static void airlift_save_ee() {
  g_ee.magic = AIRLIFT_EE_MAGIC;
  g_ee.checksum = airlift_fnv1a((const uint8_t*)&g_ee, sizeof(g_ee) - sizeof(uint32_t));
  EEPROM.put(0, g_ee);
  EEPROM.commit();
}

#if AIRLIFT_ANY_OTA
static String _airlift_hex(const uint8_t* buf, size_t len) {
  static const char hx[] = "0123456789abcdef";
  String s; s.reserve(len * 2);
  for (size_t i = 0; i < len; ++i) { s += hx[(buf[i] >> 4) & 0x0F]; s += hx[buf[i] & 0x0F]; }
  return s;
}
static String airlift_sha256_str(const String& msg) {
  br_sha256_context ctx; br_sha256_init(&ctx);
  br_sha256_update(&ctx, msg.c_str(), msg.length());
  uint8_t out[32]; br_sha256_out(&ctx, out);
  return _airlift_hex(out, 32);
}
static String airlift_hmac_sha256(const String& key, const String& msg) {
  uint8_t kpad[64]; memset(kpad, 0, sizeof(kpad));
  if (key.length() > 64) {
    br_sha256_context kc; br_sha256_init(&kc);
    br_sha256_update(&kc, key.c_str(), key.length());
    br_sha256_out(&kc, kpad);
  } else {
    memcpy(kpad, key.c_str(), key.length());
  }
  uint8_t ipad[64], opad[64];
  for (int i = 0; i < 64; ++i) { ipad[i] = kpad[i] ^ 0x36; opad[i] = kpad[i] ^ 0x5c; }
  br_sha256_context ic; br_sha256_init(&ic);
  br_sha256_update(&ic, ipad, 64);
  br_sha256_update(&ic, msg.c_str(), msg.length());
  uint8_t inner[32]; br_sha256_out(&ic, inner);
  br_sha256_context oc; br_sha256_init(&oc);
  br_sha256_update(&oc, opad, 64);
  br_sha256_update(&oc, inner, 32);
  uint8_t out[32]; br_sha256_out(&oc, out);
  return _airlift_hex(out, 32);
}
static bool airlift_const_eq(const String& a, const String& b) {
  if (a.length() != b.length() || a.length() == 0) return false;
  uint8_t d = 0;
  for (size_t i = 0; i < a.length(); ++i) d |= (uint8_t)(a[i] ^ b[i]);
  return d == 0;
}
static bool airlift_is_private_lan_server(const String& url) {
  if (!url.startsWith("http://")) return false;
  String rest = url.substring(7);
  int sl = rest.indexOf('/'); if (sl > 0) rest = rest.substring(0, sl);
  int co = rest.indexOf(':'); if (co > 0) rest = rest.substring(0, co);
  IPAddress ip; if (!ip.fromString(rest)) return false;
  return (ip[0] == 10) || (ip[0] == 192 && ip[1] == 168) || (ip[0] == 172 && ip[1] >= 16 && ip[1] <= 31);
}
static void airlift_random_nonce(char out[17]) {
  static const char hx[] = "0123456789abcdef";
  for (int i = 0; i < 8; ++i) {
    uint8_t b = (uint8_t)(RANDOM_REG32 & 0xFF);
    out[i * 2] = hx[(b >> 4) & 0x0F]; out[i * 2 + 1] = hx[b & 0x0F];
  }
  out[16] = '\0';
}
#endif

#if AIRLIFT_ENABLE_LAN
static bool airlift_nonce_seen_or_record(const String& nonce) {
  if (nonce.length() < 8) return true;
  for (int i = 0; i < 8; ++i) if (g_seen_nonces[i] == nonce) return true;
  g_seen_nonces[g_nonce_idx] = nonce; g_nonce_idx = (g_nonce_idx + 1) % 8;
  return false;
}
#endif

#if AIRLIFT_HAS_SERIAL_TEE
static inline void airlift_wan_write_byte(uint8_t b);
class AirLiftMirrorStream : public Stream {
public:
  int available() override { return ::Serial.available(); }
  int read() override { return ::Serial.read(); }
  int peek() override { return ::Serial.peek(); }
  void flush() override { ::Serial.flush(); }
  size_t write(uint8_t b) override {
#if AIRLIFT_ENABLE_LAN_SERIAL
    if (g_wclient && g_wclient.connected() && g_wclient_authed) g_wclient.write(b);
#endif
#if AIRLIFT_ENABLE_WAN_SERIAL
    airlift_wan_write_byte(b);
#endif
    return ::Serial.write(b);
  }
  size_t write(const uint8_t* buf, size_t len) override {
#if AIRLIFT_ENABLE_LAN_SERIAL
    if (g_wclient && g_wclient.connected() && g_wclient_authed) g_wclient.write(buf, len);
#endif
#if AIRLIFT_ENABLE_WAN_SERIAL
    for (size_t i = 0; i < len; ++i) airlift_wan_write_byte(buf[i]);
#endif
    return ::Serial.write(buf, len);
  }
  using Print::write;
  void begin(unsigned long baud) { ::Serial.begin(baud); }
  operator bool() { return (bool)::Serial; }
};
static AirLiftMirrorStream g_airlift_serial;
#endif

#if AIRLIFT_ENABLE_WAN_SERIAL
static inline Client* _wan_sock() {
  return g_wan_use_tls ? (Client*)&g_wan_tls_client : (Client*)&g_wan_tcp_client;
}
static inline void airlift_wan_write_byte(uint8_t b) {
  if (g_wan_connected && g_wan_authed) _wan_sock()->write(b);
}
static void airlift_wan_close(bool mark_dead) {
  if (mark_dead && g_wan_session_id.length()) g_wan_dead_session_id = g_wan_session_id;
  if (_wan_sock()->connected()) _wan_sock()->stop();
  g_wan_connected = false; g_wan_authed = false; g_wan_rxline = "";
}
#else
static inline void airlift_wan_write_byte(uint8_t) {}
#endif

#if AIRLIFT_ENABLE_LAN_SERIAL
static void airlift_service_wserial() {
  if (g_wserver.hasClient()) {
    WiFiClient incoming = g_wserver.accept();
    if (g_wclient) g_wclient.stop();
    g_wclient = incoming;
    g_wclient_authed = false; g_wclient_waiting = true; g_wclient_rxline = "";
    g_wclient_connect_ms = millis();
    char nb[17]; airlift_random_nonce(nb); g_wclient_nonce = String(nb);
    g_wclient.print("AIRLIFT_CHALLENGE " + g_wclient_nonce + "\n");
  }
  if (!g_wclient || !g_wclient.connected()) { g_wclient_authed = false; g_wclient_waiting = false; return; }
  if (g_wclient_waiting && millis() - g_wclient_connect_ms > 3500) {
    g_wclient.print("AIRLIFT_ERR timeout\n"); g_wclient.stop(); g_wclient_waiting = false; return;
  }
  while (g_wclient.available()) {
    char c = (char)g_wclient.read();
    if (c == '\r') continue;
    if (c == '\n') {
      String line = g_wclient_rxline; g_wclient_rxline = "";
      if (!g_wclient_authed) {
        if (line.startsWith("AIRLIFT_AUTH ")) {
          String sig = line.substring(13); sig.trim();
          String exp = airlift_hmac_sha256(String(g_ee.device_token), "wserial:" + g_wclient_nonce);
          if (airlift_const_eq(sig, exp)) {
            g_wclient_authed = true; g_wclient_waiting = false;
            g_wclient.print("AIRLIFT_OK\n");
          } else { g_wclient.print("AIRLIFT_ERR auth\n"); g_wclient.stop(); g_wclient_waiting = false; }
        } else { g_wclient.print("AIRLIFT_ERR expected_auth\n"); g_wclient.stop(); g_wclient_waiting = false; }
        return;
      } else {
        line.trim();
        if (line == "AIRLIFT_CMD_CHECK_OTA") g_force_check_now = true;
        else if (line == "AIRLIFT_PING") g_wclient.print("AIRLIFT_PONG\n");
      }
    } else if (g_wclient_rxline.length() < 256) g_wclient_rxline += c;
  }
}
#endif

#if AIRLIFT_HAS_TLS
static void airlift_sync_time() {
  if (g_time_synced) return;
  configTime(0, 0, "pool.ntp.org", "time.google.com", "time.cloudflare.com");
  time_t now = time(nullptr); int tries = 0;
  while (now < 1700000000UL && tries < 20) { delay(250); now = time(nullptr); tries++; }
  if (now >= 1700000000UL) g_time_synced = true;
}
#endif

static void airlift_load_prefs() {
  EEPROM.begin(sizeof(AirLiftEepromV5) + 64);
  EEPROM.get(0, g_ee);
  uint32_t expected = airlift_fnv1a((const uint8_t*)&g_ee, sizeof(g_ee) - sizeof(uint32_t));
  if (g_ee.magic != AIRLIFT_EE_MAGIC || g_ee.checksum != expected) {
    memset(&g_ee, 0, sizeof(g_ee)); g_ee.magic = AIRLIFT_EE_MAGIC;
  }
  bool dirty = false;
  if (AIRLIFT_FORCE_IDENTITY) {
    strncpy(g_ee.fleet_id, AIRLIFT_CFG_FLEET, sizeof(g_ee.fleet_id) - 1);
    strncpy(g_ee.device_id, AIRLIFT_CFG_DEVICE, sizeof(g_ee.device_id) - 1);
    strncpy(g_ee.device_token, AIRLIFT_CFG_TOKEN, sizeof(g_ee.device_token) - 1);
    g_ee.applied_build = AIRLIFT_CURRENT_BUILD;
    g_ee.pending_build = 0;
    dirty = true;
  }
  if (AIRLIFT_UPDATE_WIFI && strlen(AIRLIFT_CFG_SSID) > 0) {
    if (strcmp(g_ee.wifi_ssid, AIRLIFT_CFG_SSID) != 0 || strcmp(g_ee.wifi_pass, AIRLIFT_CFG_PASS) != 0) {
      g_ee.wifi_ch = 0; memset(g_ee.wifi_bssid, 0, 6);
    }
    strncpy(g_ee.wifi_ssid, AIRLIFT_CFG_SSID, sizeof(g_ee.wifi_ssid) - 1);
    strncpy(g_ee.wifi_pass, AIRLIFT_CFG_PASS, sizeof(g_ee.wifi_pass) - 1);
    dirty = true;
  }
  if (strlen(AIRLIFT_CFG_API_BASE) > 0) { strncpy(g_ee.api_base, AIRLIFT_CFG_API_BASE, sizeof(g_ee.api_base) - 1); dirty = true; }
  if (strlen(AIRLIFT_CFG_CLOUD_GLOBAL) > 0) { strncpy(g_ee.cloud_global, AIRLIFT_CFG_CLOUD_GLOBAL, sizeof(g_ee.cloud_global) - 1); dirty = true; }
  else if (AIRLIFT_FORCE_IDENTITY) { g_ee.cloud_global[0] = '\0'; dirty = true; }
  if (strlen(AIRLIFT_CFG_CLOUD_FL) > 0) { strncpy(g_ee.cloud_fl, AIRLIFT_CFG_CLOUD_FL, sizeof(g_ee.cloud_fl) - 1); dirty = true; }
  else if (AIRLIFT_FORCE_IDENTITY) { g_ee.cloud_fl[0] = '\0'; dirty = true; }
  if (strlen(AIRLIFT_CFG_CLOUD_DEV) > 0) { strncpy(g_ee.cloud_dev, AIRLIFT_CFG_CLOUD_DEV, sizeof(g_ee.cloud_dev) - 1); dirty = true; }
  else if (AIRLIFT_FORCE_IDENTITY) { g_ee.cloud_dev[0] = '\0'; dirty = true; }
  if (g_ee.applied_build == 0 && AIRLIFT_CURRENT_BUILD > 0) { g_ee.applied_build = AIRLIFT_CURRENT_BUILD; dirty = true; }
  if (dirty) airlift_save_ee();
  airlift_rtc_load();
}

static bool airlift_boot_button_held() {
#if AIRLIFT_BOOT_BTN_PIN >= 0
  pinMode(AIRLIFT_BOOT_BTN_PIN, INPUT_PULLUP);
  if (digitalRead(AIRLIFT_BOOT_BTN_PIN) != LOW) return false;
  unsigned long t0 = millis();
  while (millis() - t0 < 320) {
    if (digitalRead(AIRLIFT_BOOT_BTN_PIN) != LOW) return false;
    delay(15);
  }
  return true;
#else
  return false;
#endif
}

static int airlift_running_build() {
  return g_ee.pending_build > 0 ? g_ee.pending_build : (g_ee.applied_build > 0 ? g_ee.applied_build : AIRLIFT_CURRENT_BUILD);
}

static bool airlift_wifi_connect_fast() {
  if (strlen(g_ee.wifi_ssid) == 0) return false;
  if (WiFi.status() == WL_CONNECTED) { g_wifi_active = true; return true; }
  WiFi.mode(AIRLIFT_NET_MODE == 1 ? WIFI_AP_STA : WIFI_STA);

  if (g_ee.wifi_ch > 0) {
    WiFi.begin(g_ee.wifi_ssid, g_ee.wifi_pass, g_ee.wifi_ch, g_ee.wifi_bssid);
    unsigned long t0 = millis(); bool blink = false;
    while (WiFi.status() != WL_CONNECTED && millis() - t0 < 3500) { airlift_led_write(blink = !blink); delay(500); }
    if (WiFi.status() == WL_CONNECTED) {
      g_wifi_active = true;
      airlift_led_connected();
      ::Serial.print(F("[AirLift] WiFi connected: "));
      ::Serial.print(WiFi.localIP());
      ::Serial.print(F(" (build #"));
      ::Serial.print(airlift_running_build());
      ::Serial.println(F(")"));
      return true;
    }
    g_ee.wifi_ch = 0; airlift_save_ee(); WiFi.disconnect(false);
  }

  WiFi.begin(g_ee.wifi_ssid, g_ee.wifi_pass);
  unsigned long t0 = millis(); bool blink = false;
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 8000) { airlift_led_write(blink = !blink); delay(500); }
  if (WiFi.status() == WL_CONNECTED) {
    g_wifi_active = true;
    uint8_t* b = WiFi.BSSID();
    if (b && WiFi.channel() > 0) { memcpy(g_ee.wifi_bssid, b, 6); g_ee.wifi_ch = (uint8_t)WiFi.channel(); airlift_save_ee(); }
    airlift_led_connected();
    ::Serial.print(F("[AirLift] WiFi connected: "));
    ::Serial.print(WiFi.localIP());
    ::Serial.print(F(" (build #"));
    ::Serial.print(airlift_running_build());
    ::Serial.println(F(")"));
    return true;
  }
  ::Serial.print(F("[AirLift] WiFi connect failed (ssid len="));
  ::Serial.print((int)strlen(g_ee.wifi_ssid));
  ::Serial.println(F(")"));
  airlift_led_pattern(5, 70, 70);
  return false;
}

static void airlift_wifi_shutdown_clean() {
#if AIRLIFT_ENABLE_WAN_SERIAL
  airlift_wan_close(false);
#endif
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  WiFi.forceSleepBegin();
  delay(1);
  g_wifi_active = false;
  airlift_led_release();
}

#if AIRLIFT_ENABLE_WAN_SERIAL
static void airlift_wan_try_connect(const String& host, uint16_t port, bool use_tls, const String& session_id) {
  if (!host.length() || port == 0 || !session_id.length()) return;
  if (session_id == g_wan_dead_session_id) return;
  if (g_wan_connected && g_wan_session_id == session_id) return;
  if (g_wan_session_id != session_id) { g_wan_retries = 0; g_wan_next_retry_ms = 0; }
  if (g_wan_retries >= 3) { g_wan_dead_session_id = session_id; return; }
  if (g_wan_next_retry_ms > 0 && millis() < g_wan_next_retry_ms) return;
  airlift_wan_close(false);
  g_wan_use_tls = use_tls; g_wan_session_id = session_id;
  bool ok = false;
  if (use_tls) { g_wan_tls_client.setTrustAnchors(&g_root_cas); ok = g_wan_tls_client.connect(host.c_str(), port); }
  else { ok = g_wan_tcp_client.connect(host.c_str(), port); }
  if (!ok) {
    g_wan_retries++; g_wan_next_retry_ms = millis() + (unsigned long)(2000 << (g_wan_retries - 1));
    if (g_wan_retries >= 3) g_wan_dead_session_id = session_id;
    return;
  }
  g_wan_connected = true; g_wan_authed = false; g_wan_rxline = "";
}

static void airlift_service_wan_serial() {
  if (!g_wan_connected) return;
  Client* s = _wan_sock();
  if (!s->connected()) {
    airlift_wan_close(false); g_wan_retries++;
    if (g_wan_retries >= 3) g_wan_dead_session_id = g_wan_session_id;
    else g_wan_next_retry_ms = millis() + (unsigned long)(2000 << (g_wan_retries - 1));
    return;
  }
  while (s->available()) {
    char c = (char)s->read(); if (c == '\r') continue;
    if (c == '\n') {
      String line = g_wan_rxline; g_wan_rxline = ""; line.trim();
      if (!g_wan_authed) {
        if (line.startsWith("AIRLIFT_WAN_CHALLENGE ")) {
          String nonce = line.substring(22); nonce.trim();
          String sig = airlift_hmac_sha256(String(g_ee.device_token), "wan:" + nonce);
          s->print("AIRLIFT_WAN_AUTH " + String(g_ee.device_id) + " " + sig + "\n");
        } else if (line == "AIRLIFT_WAN_OK") { g_wan_authed = true; g_wan_retries = 0; }
        else if (line.startsWith("AIRLIFT_WAN_ERR")) { airlift_wan_close(true); return; }
      } else {
        if (line == "AIRLIFT_CMD_CHECK_OTA") g_force_check_now = true;
        else if (line == "AIRLIFT_PING") s->print("AIRLIFT_PONG " + String(g_ee.applied_build) + "\n");
        else if (line.startsWith("AIRLIFT_MIGRATE ")) {
          int p1 = line.indexOf(' ', 16);
          int p2 = p1 > 0 ? line.indexOf(' ', p1 + 1) : -1;
          int p3 = p2 > 0 ? line.indexOf(' ', p2 + 1) : -1;
          if (p1 > 0 && p2 > 0 && p3 > 0) {
            String nh = line.substring(16, p1);
            uint16_t np = (uint16_t)line.substring(p1 + 1, p2).toInt();
            String nn = line.substring(p2 + 1, p3);
            String ns = line.substring(p3 + 1);
            String exp = airlift_hmac_sha256(String(g_ee.device_token), "migrate|" + nh + "|" + String(np) + "|" + nn);
            if (airlift_const_eq(ns, exp) && np > 0) {
              String old_sid = g_wan_session_id;
              airlift_wan_close(false); g_wan_retries = 0; g_wan_next_retry_ms = 0;
              airlift_wan_try_connect(nh, np, g_wan_use_tls, old_sid + "_m");
              return;
            }
          }
        }
      }
    } else if (g_wan_rxline.length() < 320) g_wan_rxline += c;
  }
}
#endif

#if AIRLIFT_ANY_OTA
static bool airlift_http_get_manifest(const String& url, int& out_build, String& out_dl, String& out_sha256, const char* tier_label = "") {
  if (!url.length() || WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http; bool begun = false;
#if AIRLIFT_HAS_TLS
  BearSSL::WiFiClientSecure sc;
  if (url.startsWith("https://")) { airlift_sync_time(); sc.setTrustAnchors(&g_root_cas); begun = http.begin(sc, url); }
#endif
  WiFiClient pc;
  if (!begun && url.startsWith("http://")) begun = http.begin(pc, url);
  if (!begun) return false;
  http.setTimeout(url.startsWith("https://") ? 8000 : 3000);
  http.addHeader("Authorization", "Bearer " + String(g_ee.device_token));
  int code = http.GET();
  if (code != 200) {
    ::Serial.print(F("[AirLift] Manifest "));
    if (tier_label && tier_label[0]) {
      ::Serial.print(F("["));
      ::Serial.print(tier_label);
      ::Serial.print(F("] "));
    }
    ::Serial.print(F("HTTP "));
    ::Serial.print(code);
    if (code < 0) {
      ::Serial.print(F(" ("));
      ::Serial.print(http.errorToString(code));
      ::Serial.print(F(")"));
    }
    ::Serial.println();
    http.end();
    return false;
  }
  String body = http.getString(); http.end();
  DynamicJsonDocument doc(1024);
  DeserializationError jerr = deserializeJson(doc, body);
  if (jerr) {
    ::Serial.print(F("[AirLift] Manifest JSON error: "));
    ::Serial.println(jerr.c_str());
    return false;
  }
  out_build = doc["target_build"] | (doc["version"] | 0);
  out_dl = String((const char*)(doc["download_url"] | (doc["firmware_url"] | "")));
  out_sha256 = String((const char*)(doc["sha256"] | ""));
#if AIRLIFT_ENABLE_WAN_SERIAL
  JsonObject ws = doc["wan_session"];
  if (!ws.isNull()) {
    String wh = String((const char*)(ws["host"] | ""));
    uint16_t wp = (uint16_t)(ws["port"] | 0);
    bool wtls = ws["tls"] | false;
    String wsid = String((const char*)(ws["session_id"] | ""));
    if (wh.length() && wp > 0 && wsid.length()) airlift_wan_try_connect(wh, wp, wtls, wsid);
  }
#endif
  return out_build > 0 && out_dl.length() > 0;
}

static bool airlift_flash_with_sha256(const String& url, int target_build, const String& expected_sha256) {
  airlift_led_pattern(2, 120, 120);
  HTTPClient http; bool begun = false;
#if AIRLIFT_HAS_TLS
  BearSSL::WiFiClientSecure sc;
  if (url.startsWith("https://")) { airlift_sync_time(); sc.setTrustAnchors(&g_root_cas); begun = http.begin(sc, url); }
#endif
  WiFiClient pc;
  if (!begun && url.startsWith("http://")) begun = http.begin(pc, url);
  if (!begun) { ::Serial.println(F("[AirLift] OTA begin failed (HTTP client init).")); airlift_led_pattern(5, 70, 70); return false; }
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.setTimeout(30000);
  http.addHeader("Authorization", "Bearer " + String(g_ee.device_token));
  int code = http.GET();
  if (code != 200) {
    ::Serial.print(F("[AirLift] OTA download HTTP "));
    ::Serial.print(code);
    if (code < 0) {
      ::Serial.print(F(" ("));
      ::Serial.print(http.errorToString(code));
      ::Serial.print(F(")"));
    }
    ::Serial.println();
    http.end(); airlift_led_pattern(5, 70, 70); return false;
  }
  int total = http.getSize();
  if (total <= 0) {
    ::Serial.print(F("[AirLift] OTA invalid content length: "));
    ::Serial.println(total);
    http.end(); airlift_led_pattern(5, 70, 70); return false;
  }
  if (!Update.begin((size_t)total)) {
    ::Serial.print(F("[AirLift] OTA Update.begin failed (size="));
    ::Serial.print(total);
    ::Serial.print(F(" err="));
    ::Serial.print(Update.getError());
    ::Serial.println(F(")"));
    http.end(); airlift_led_pattern(5, 70, 70); return false;
  }
  WiFiClient* stream = http.getStreamPtr();
  br_sha256_context sctx; br_sha256_init(&sctx);
  uint8_t buf[1024]; size_t written = 0; int next_pct = 25; unsigned long last_data = millis(); unsigned long lf = 0; bool lon = false;
  while (written < (size_t)total) {
    size_t avail = stream->available();
    if (avail) {
      size_t rd = stream->readBytes(buf, avail > sizeof(buf) ? sizeof(buf) : avail);
      if (rd > 0) {
        if (Update.write(buf, rd) != rd) {
          ::Serial.print(F("[AirLift] OTA write error at "));
          ::Serial.print(written);
          ::Serial.print(F("/"));
          ::Serial.print(total);
          ::Serial.print(F(" err="));
          ::Serial.println(Update.getError());
          http.end(); airlift_led_pattern(5, 70, 70); return false;
        }
        br_sha256_update(&sctx, buf, rd); written += rd; last_data = millis();
        int pct = (int)((written * 100ULL) / (size_t)total);
        if (pct >= next_pct && next_pct < 100) {
          ::Serial.print(F("[AirLift] OTA download: "));
          ::Serial.print(next_pct);
          ::Serial.print(F("% ("));
          ::Serial.print(written / 1024);
          ::Serial.print(F("/"));
          ::Serial.print(total / 1024);
          ::Serial.println(F(" KB)"));
          next_pct += 25;
        }
        if (millis() - lf >= 80) { lf = millis(); airlift_led_write(lon = !lon); }
      }
    } else if (millis() - last_data > 20000) {
      ::Serial.print(F("[AirLift] OTA read stall timeout at "));
      ::Serial.print(written);
      ::Serial.print(F("/"));
      ::Serial.print(total);
      ::Serial.println(F(" bytes"));
      http.end(); airlift_led_pattern(5, 70, 70); return false;
    } else {
      delay(5);
    }
    yield();
  }
  http.end();
  ::Serial.print(F("[AirLift] OTA download: 100% ("));
  ::Serial.print(written / 1024);
  ::Serial.print(F("/"));
  ::Serial.print(total / 1024);
  ::Serial.println(F(" KB)"));
  uint8_t digest[32]; br_sha256_out(&sctx, digest);
  if (expected_sha256.length() == 64 && !airlift_const_eq(_airlift_hex(digest, 32), expected_sha256)) {
    ::Serial.println(F("[AirLift] OTA SHA-256 mismatch — aborting flash."));
    airlift_led_pattern(5, 70, 70); return false;
  }
  if (!Update.end(true)) {
    ::Serial.print(F("[AirLift] OTA Update.end failed err="));
    ::Serial.println(Update.getError());
    airlift_led_pattern(5, 70, 70); return false;
  }
  g_ee.pending_build = target_build; g_ee.ota_due = 0; g_rtc.ota_due = 0; airlift_save_ee(); airlift_rtc_save();
  airlift_led_write(false);
  ESP.restart();
  return true;
}

static void _airlift_post_notify(const String& notify_url, const String& payload) {
  HTTPClient http; bool begun = false;
#if AIRLIFT_HAS_TLS
  BearSSL::WiFiClientSecure sc;
  if (notify_url.startsWith("https://")) { airlift_sync_time(); sc.setTrustAnchors(&g_root_cas); begun = http.begin(sc, notify_url); }
#endif
  WiFiClient pc;
  if (!begun && notify_url.startsWith("http://")) begun = http.begin(pc, notify_url);
  if (!begun) return;
  http.setTimeout(5000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", "Bearer " + String(g_ee.device_token));
  http.POST(payload); http.end();
}

static void airlift_notify_boot_success() {
  if (g_boot_confirmed) return;
  if (g_ee.pending_build > 0) {
    int done_build = g_ee.pending_build;
    g_ee.applied_build = done_build; g_ee.pending_build = 0; airlift_save_ee();
    airlift_led_pattern(3, 350, 200);
    String payload = "{\"device_id\":\"" + String(g_ee.device_id) + "\",\"new_build\":" + String(done_build) + ",\"status\":\"ok\"}";
#if AIRLIFT_ENABLE_LAN
    if (strlen(g_ee.api_base) > 0) _airlift_post_notify(String(g_ee.api_base) + "/api/device/notify_flash", payload);
#endif
#if AIRLIFT_ENABLE_CLOUD || AIRLIFT_ENABLE_WAN_SERIAL
    String cfl = strlen(g_ee.cloud_global) > 0 ? String(g_ee.cloud_global) : String(g_ee.cloud_fl);
    int ui = cfl.indexOf("/users/");
    if (ui > 0) {
      int s1 = cfl.indexOf('/', ui + 7);
      int s2 = s1 > 0 ? cfl.indexOf('/', s1 + 1) : -1;
      if (s2 > 0) _airlift_post_notify(cfl.substring(0, s2) + "/api/device/notify_flash", payload);
    }
#endif
  }
  g_boot_confirmed = true;
}

static bool airlift_check_ota(const String& server_override = "") {
  if (WiFi.status() != WL_CONNECTED) return false;
  int current_ref = g_ee.applied_build > 0 ? g_ee.applied_build : AIRLIFT_CURRENT_BUILD;
  String urls[4]; const char* url_labels[4]; int uc = 0;
#if AIRLIFT_ENABLE_LAN
  String lan_base = server_override.length() ? server_override : String(g_ee.api_base);
  if (lan_base.startsWith("http://") || lan_base.startsWith("https://")) {
    url_labels[uc] = "LAN";
    urls[uc++] = lan_base + "/api/manifest?fleet=" + String(g_ee.fleet_id) + "&device=" + String(g_ee.device_id) + "&build=" + String(current_ref);
  }
#endif
#if AIRLIFT_ENABLE_CLOUD || AIRLIFT_ENABLE_WAN_SERIAL
  // Strict order guarantees tie-breaker priority: All Nodes (global) > Fleet > Node
  if (strlen(g_ee.cloud_global) > 0) { url_labels[uc] = "All Nodes"; urls[uc++] = String(g_ee.cloud_global); }
  if (strlen(g_ee.cloud_fl) > 0)     { url_labels[uc] = "Fleet";     urls[uc++] = String(g_ee.cloud_fl); }
  if (strlen(g_ee.cloud_dev) > 0)    { url_labels[uc] = "Node";      urls[uc++] = String(g_ee.cloud_dev); }
#endif
  int best_tb = current_ref;
  String best_dl, best_sha;
  bool got_manifest = false;
  for (int i = 0; i < uc; ++i) {
    int tb = 0; String dl, sha;
    if (airlift_http_get_manifest(urls[i], tb, dl, sha, url_labels[i])) {
      got_manifest = true;
      ::Serial.print(F("[AirLift] Manifest ["));
      ::Serial.print(url_labels[i]);
      ::Serial.print(F("] build #"));
      ::Serial.print(tb);
      ::Serial.print(F(" (current #"));
      ::Serial.print(current_ref);
      ::Serial.println(F(")"));
      if (tb > best_tb) {
        best_tb = tb;
        best_dl = dl;
        best_sha = sha;
      }
    }
  }
  if (best_tb > current_ref) {
    ::Serial.print(F("[AirLift] Starting OTA update to build #"));
    ::Serial.print(best_tb);
    ::Serial.println(F("..."));
    airlift_flash_with_sha256(best_dl, best_tb, best_sha);
    return true;
  }
  if (got_manifest) {
    ::Serial.println(F("[AirLift] Already up to date."));
  }
  return false;
}
#else
static inline void airlift_notify_boot_success() { g_boot_confirmed = true; }
static inline bool airlift_check_ota(const String& = "") { return false; }
#endif

#if AIRLIFT_ENABLE_LAN
static void airlift_send_beacon() {
  if (WiFi.status() != WL_CONNECTED || strlen(g_ee.device_token) == 0) return;
  String th = airlift_sha256_str("beacon:" + String(g_ee.device_token));
  int tcp_p = 0;
#if AIRLIFT_ENABLE_LAN_SERIAL
  tcp_p = AIRLIFT_WSERIAL_PORT;
#endif
  String payload = "{\"v\":5,\"device_id\":\"" + String(g_ee.device_id) +
                   "\",\"token_hash\":\"" + th +
                   "\",\"ip\":\"" + WiFi.localIP().toString() +
                   "\",\"build\":" + String(g_ee.applied_build) +
                   ",\"tcp\":" + String(tcp_p) + "}";
  g_udp.beginPacket(IPAddress(255, 255, 255, 255), AIRLIFT_UDP_PORT);
  g_udp.write((const uint8_t*)payload.c_str(), payload.length());
  g_udp.endPacket();
}
static void airlift_handle_udp() {
  int ps = g_udp.parsePacket(); if (ps <= 0) return;
  char raw[512]; int len = g_udp.read(raw, sizeof(raw) - 1); if (len <= 0) return; raw[len] = '\0';
  StaticJsonDocument<512> doc; if (deserializeJson(doc, raw)) return;
  int ver = doc["v"] | 0; String cmd = String((const char*)(doc["cmd"] | ""));
  if ((ver != 4 && ver != 5) || cmd != "check_update") return;
  String dev_id = String((const char*)(doc["device_id"] | ""));
  String server = String((const char*)(doc["server"] | ""));
  String nonce  = String((const char*)(doc["nonce"] | ""));
  String sig    = String((const char*)(doc["sig"] | ""));
  if (dev_id != String(g_ee.device_id)) return;
  if (!airlift_is_private_lan_server(server)) return;
  if (airlift_nonce_seen_or_record(nonce)) return;
  String exp = airlift_hmac_sha256(String(g_ee.device_token), "check_update|" + dev_id + "|" + server + "|" + nonce);
  if (!airlift_const_eq(sig, exp)) return;
  airlift_check_ota(server);
}
#endif

static void airlift_run_sync_check_and_shutdown() {
  if (airlift_wifi_connect_fast()) {
#if AIRLIFT_ENABLE_LAN
    g_udp.begin(AIRLIFT_UDP_PORT);
    airlift_send_beacon();
#endif
    airlift_notify_boot_success();
    airlift_check_ota("");
  }
  airlift_wifi_shutdown_clean();
}

static void airlift_ota_tick() {
  if (g_force_check_now) {
    g_force_check_now = false;
    if (!g_wifi_active) airlift_wifi_connect_fast();
    airlift_notify_boot_success();
    airlift_check_ota("");
#if AIRLIFT_OFFLINE_PROJECT
    airlift_wifi_shutdown_clean();
#endif
  }
#if AIRLIFT_PING_ENABLED
  uint64_t now_sec = airlift_total_sec();
  if (AIRLIFT_PING_INTERVAL_SEC > 0 && (now_sec - g_last_poll_sec) >= AIRLIFT_PING_INTERVAL_SEC) {
    g_last_poll_sec = now_sec;
#if AIRLIFT_OFFLINE_PROJECT && !AIRLIFT_INSTANT_BOOT
    g_rtc.ota_due = 1; airlift_rtc_save();
    g_ee.ota_due = 1; airlift_save_ee();
    ESP.restart();
#elif AIRLIFT_OFFLINE_PROJECT
    airlift_run_sync_check_and_shutdown();
#else
    if (WiFi.status() == WL_CONNECTED) airlift_check_ota("");
#endif
  }
#endif
#if AIRLIFT_ENABLE_LAN
  if (g_wifi_active && WiFi.status() == WL_CONNECTED) {
    airlift_handle_udp();
    unsigned long nm = millis();
    if (nm - g_last_beacon_ms >= 5000) { g_last_beacon_ms = nm; airlift_send_beacon(); }
  }
#endif
#if AIRLIFT_ENABLE_LAN_SERIAL
  if (g_wifi_active && WiFi.status() == WL_CONNECTED) airlift_service_wserial();
#endif
#if AIRLIFT_ENABLE_WAN_SERIAL
  if (g_wifi_active && WiFi.status() == WL_CONNECTED) airlift_service_wan_serial();
#endif
}

static void smartDelay(unsigned long ms) {
  unsigned long start = millis();
  while (millis() - start < ms) { airlift_ota_tick(); delay(10); }
}

struct AirLiftHelper {
  void checkNow() { g_force_check_now = true; airlift_ota_tick(); }
  bool isWifiActive() const { return g_wifi_active && (WiFi.status() == WL_CONNECTED); }
  void deepSleep(uint64_t seconds) {
    g_rtc.elapsed_sec = airlift_total_sec() + seconds;
    airlift_rtc_save();
    airlift_wifi_shutdown_clean();
    ::Serial.flush();
    ESP.deepSleep(seconds * 1000000ULL);
  }
};
static AirLiftHelper AirLift;

// ---- User global code ----
{USER_GLOBALS}

#if AIRLIFT_HAS_SERIAL_TEE
#define Serial g_airlift_serial
#endif

void setup() {
  ::Serial.begin(115200);
  g_last_ms = millis();
  airlift_load_prefs();
  airlift_led_init();

  bool btn_forced = airlift_boot_button_held();
  bool is_ds_wake = (ESP.getResetInfoPtr()->reason == REASON_DEEP_SLEEP_AWAKE);
  bool should_skip_wifi = false;
#if AIRLIFT_DEEP_SLEEP
  if (is_ds_wake && !btn_forced && !g_rtc.ota_due) {
#if AIRLIFT_PING_ENABLED
    if (airlift_total_sec() < AIRLIFT_PING_INTERVAL_SEC) should_skip_wifi = true;
#else
    should_skip_wifi = true;
#endif
  }
#endif
  if (btn_forced || g_rtc.ota_due) {
    should_skip_wifi = false;
    g_rtc.ota_due = 0; airlift_rtc_save();
    if (g_ee.ota_due) { g_ee.ota_due = 0; airlift_save_ee(); }
  }

  if (!should_skip_wifi) {
#if AIRLIFT_OFFLINE_PROJECT
    g_rtc.elapsed_sec = 0; airlift_rtc_save();
    g_last_poll_sec = airlift_total_sec();
    airlift_run_sync_check_and_shutdown();
#else
    if (airlift_wifi_connect_fast()) {
#if AIRLIFT_ENABLE_LAN
      g_udp.begin(AIRLIFT_UDP_PORT);
      airlift_send_beacon();
#endif
#if AIRLIFT_ENABLE_LAN_SERIAL
      g_wserver.begin();
#endif
      airlift_notify_boot_success();
      airlift_check_ota("");
    }
    if (AIRLIFT_NET_MODE == 2) WiFi.mode(WIFI_AP);
    g_last_poll_sec = airlift_total_sec();
#endif
  }

  {USER_SETUP}
}

void loop() {
  airlift_ota_tick();
  {USER_LOOP}
}
'''

WARMUP_USER_CODE = """void setup() { Serial.println("warm-up"); }
void loop() { delay(1000); }
"""
WARMUP_FALLBACK_CODE = "void setup() { Serial.println(\"warm-up\"); }\nvoid loop() { delay(1000); }\n"

PROV_USER_CODE = """void setup() {
  Serial.println("AirLift v5 Bootloader Initialized & Connected!");
}
void loop() {
  static unsigned long p = 0;
  if (millis() - p >= 3000) { p = millis(); Serial.println("[AirLift v5] Standing by for OTA updates..."); }
}
"""

SETUP_HTML = r'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="airlift-token" content="{{ session_token }}">
    <title>AirLift Studio Setup</title>
    <link rel="icon" type="image/svg+xml" href="/static/icons/airlift.svg">
    <link rel="icon" type="image/png" href="/static/icons/favicon.png">
    <script src="/static/vendor/tailwind/tailwindcss.min.js"></script>
    <link rel="stylesheet" href="/static/vendor/phosphor/bold/style.css">
    <link rel="stylesheet" href="/static/vendor/fonts/fonts.css">
    <script>
        tailwind.config = {
            theme: {
                extend: {
                    colors: {
                        ardBg: '#14161b',
                        ardPanel: '#1a1c23',
                        ardLog: '#0f1116',
                        ardBorder: '#2a2d37',
                        ardTeal: '#00b4b6',
                        ardTextMain: '#e4e7ef',
                        ardTextMuted: '#8a92a4'
                    },
                    fontFamily: { sans: ['Inter', 'sans-serif'], mono: ['JetBrains Mono', 'monospace'] }
                }
            }
        }
    </script>
    <style>
        html, body {
            margin: 0;
            padding: 0;
            width: 100%;
            height: 100%;
            overflow: hidden;
            background-color: #14161b;
            color: #e4e7ef;
        }
        .loader {
            border: 2.5px solid #2a2d37;
            border-top: 2.5px solid #00b4b6;
            border-radius: 50%;
            width: 18px;
            height: 18px;
            animation: spin 0.9s linear infinite;
        }
        @keyframes spin { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
    </style>
</head>
<body class="font-sans antialiased flex flex-col bg-ardBg text-ardTextMain">
    <div class="flex flex-col h-full w-full px-6 py-5 justify-between box-border">
        <!-- Horizontal Brand Header -->
        <div class="flex items-center gap-4 pb-3.5 border-b border-ardBorder flex-shrink-0">
            <img src="/static/icons/airlift.svg" alt="AirLift Studio" class="w-[52px] h-[52px] flex-shrink-0 drop-shadow-md">
            <div class="min-w-0 flex-1">
                <div class="flex items-center gap-2.5">
                    <h1 class="text-[23px] font-bold tracking-tight leading-tight text-white">
                        <span class="text-ardTeal">AirLift</span> Studio
                    </h1>
                    <span class="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-[#122b2e] text-ardTeal border border-[#1f5a5c]">v{{ app_version|default('2.0.3') }}</span>
                </div>
                <p class="text-xs text-ardTextMuted mt-0.5 truncate">Setting up compilers and ESP32/ESP8266 toolchains.</p>
            </div>
        </div>

        <!-- Progress + Status -->
        <div class="pt-3.5 pb-2.5 flex-shrink-0">
            <div class="flex items-center gap-2.5 mb-2">
                <div class="loader flex-shrink-0" id="spinner"></div>
                <div id="status-text" class="font-medium text-white text-[13px] flex-1 truncate">Initializing...</div>
                <span id="pct-text" class="text-xs font-mono font-semibold text-ardTeal tabular-nums flex-shrink-0">0%</span>
            </div>
            <div class="w-full bg-[#20232b] rounded-full h-1.5 overflow-hidden border border-ardBorder">
                <div id="pbar" class="bg-ardTeal h-full rounded-full transition-all duration-300" style="width: 4%;"></div>
            </div>
        </div>

        <!-- Wide Compact Log Console -->
        <div class="flex flex-col flex-1 min-h-0">
            <div class="flex items-center justify-between px-3 py-1 bg-ardPanel border border-b-0 border-ardBorder rounded-t-lg flex-shrink-0">
                <span class="text-[10px] font-mono font-semibold tracking-wider text-ardTextMuted">SETUP LOG</span>
            </div>
            <div id="logs" class="w-full bg-ardLog border border-ardBorder rounded-b-lg p-2.5 font-mono text-[11px] leading-relaxed text-ardTextMuted overflow-y-auto whitespace-pre-wrap" style="height: 140px; max-height: 140px;">Starting checks...</div>
        </div>

        <!-- Error Retry Action -->
        <div id="retry-row" class="hidden w-full pt-3 items-center justify-end gap-3 flex-shrink-0">
            <button type="button" id="retry-btn" onclick="retrySetup()" class="px-5 h-[40px] rounded-full bg-ardTeal hover:bg-[#00c8ca] text-[#0b1417] text-[13px] font-semibold transition-colors cursor-pointer inline-flex items-center gap-2 disabled:opacity-50 disabled:pointer-events-none whitespace-nowrap">
                <i class="ph-bold ph-arrows-clockwise text-sm"></i>
                <span>Retry Setup</span>
            </button>
        </div>
    </div>
    <script>
        const _alToken = (document.querySelector('meta[name="airlift-token"]') || {}).content || '';
        let _setupTimer = null;

        function pollSetupStatus() {
            if (_setupTimer) clearInterval(_setupTimer);
            _setupTimer = setInterval(() => {
                fetch('/api/setup_status', { headers: { 'X-AirLift-Token': _alToken } }).then(r=>r.json()).then(data => {
                    const st = document.getElementById('status-text');
                    const pct = document.getElementById('pct-text');
                    const pb = document.getElementById('pbar');
                    const sp = document.getElementById('spinner');
                    const rr = document.getElementById('retry-row');
                    const rb = document.getElementById('retry-btn');
                    const prog = Math.max(0, Math.min(100, Math.round(data.progress || 0)));
                    st.innerText = data.stage || data.status || 'Configuring...';
                    pct.innerText = prog + '%';
                    pb.style.width = Math.max(4, prog) + '%';
                    const lg = document.getElementById('logs');
                    if (data.log && lg.innerText !== data.log) {
                        lg.innerText = data.log;
                        lg.scrollTop = lg.scrollHeight;
                    }
                    if (data.done) {
                        clearInterval(_setupTimer);
                        _setupTimer = null;
                        pct.innerText = '100%';
                        pb.style.width = '100%';
                        try {
                            if (window.pywebview && window.pywebview.api && window.pywebview.api.expand_to_ide_window) {
                                window.pywebview.api.expand_to_ide_window();
                            }
                        } catch (e) {}
                        setTimeout(() => window.location.reload(), 120);
                        return;
                    }
                    if (data.error) {
                        clearInterval(_setupTimer);
                        _setupTimer = null;
                        st.innerText = "Setup Failed! Check Logs Below.";
                        st.classList.add("text-red-400");
                        pct.classList.remove("text-ardTeal");
                        pct.classList.add("text-red-400");
                        sp.style.display = "none";
                        pb.classList.remove("bg-ardTeal");
                        pb.classList.add("bg-red-500");
                        rr.classList.remove("hidden");
                        rr.classList.add("flex");
                        rb.disabled = false;
                    }
                }).catch(() => {});
            }, 500);
        }

        function retrySetup() {
            const st = document.getElementById('status-text');
            const pct = document.getElementById('pct-text');
            const pb = document.getElementById('pbar');
            const sp = document.getElementById('spinner');
            const rr = document.getElementById('retry-row');
            const rb = document.getElementById('retry-btn');
            const lg = document.getElementById('logs');
            rb.disabled = true;
            st.classList.remove("text-red-400");
            st.innerText = "Retrying setup...";
            pct.classList.remove("text-red-400");
            pct.classList.add("text-ardTeal");
            pct.innerText = "5%";
            sp.style.display = "";
            pb.classList.remove("bg-red-500");
            pb.classList.add("bg-ardTeal");
            pb.style.width = "5%";
            lg.innerText = "Starting retry...\n";
            rr.classList.add("hidden");
            rr.classList.remove("flex");
            fetch('/api/setup/retry', {
                method: 'POST',
                headers: { 'X-AirLift-Token': _alToken }
            }).then(() => {
                pollSetupStatus();
            }).catch(() => {
                rb.disabled = false;
                rr.classList.remove("hidden");
                rr.classList.add("flex");
                st.innerText = "Could not reach setup service. Please retry.";
                st.classList.add("text-red-400");
            });
        }

        pollSetupStatus();
    </script>
</body>
</html>
'''

AUTH_CALLBACK_HTML = r'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="airlift-token" content="{{ session_token|default('') }}">
    <title>AirLift Studio - Authentication</title>
    <link rel="icon" type="image/svg+xml" href="/static/icons/airlift.svg">
    <link rel="icon" type="image/png" href="/static/icons/favicon.png">
    <style>
        body {
            background-color: #0d0e12;
            color: #e0e2ec;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            display: flex; align-items: center; justify-content: center;
            height: 100vh; margin: 0;
        }
        .card {
            background-color: #17191f; border: 1px solid #282a36; border-radius: 16px;
            padding: 40px; max-width: 440px; text-align: center;
            box-shadow: 0 10px 30px rgba(0,0,0,0.5);
        }
        h1 { color: #00b4b6; font-size: 22px; margin: 12px 0 8px 0; }
        p { color: #8e92a4; font-size: 13px; line-height: 1.6; margin: 0 0 20px 0; }
        .badge { display: inline-flex; align-items: center; gap: 6px; padding: 6px 14px; border-radius: 20px; font-size: 12px; font-weight: 600; }
        .success { background: rgba(16, 185, 129, 0.15); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.3); }
        .error { background: rgba(239, 68, 68, 0.15); color: #ef4444; border: 1px solid rgba(239, 68, 68, 0.3); }
    </style>
</head>
<body>
    <div class="card">
        <img src="/static/icons/airlift.svg" alt="AirLift Studio" style="width:56px;height:56px;margin:0 auto 14px auto;display:block;">
        {% if success %}
            <div class="badge success"><span>&#10003;</span> Authentication Successful</div>
            <h1>Connected to AirLift Studio</h1>
            <p>Signed in as <strong>{{ email }}</strong>.<br>You can safely close this browser tab and return to AirLift Studio.</p>
            <script>setTimeout(() => { window.close(); }, 2500);</script>
        {% else %}
            <div class="badge error"><span>&#10007;</span> Sign In Failed</div>
            <h1>Authentication Error</h1>
            <p>{{ error }}</p>
        {% endif %}
    </div>
</body>
</html>
'''
