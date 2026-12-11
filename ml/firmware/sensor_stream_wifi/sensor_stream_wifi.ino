// =====================================================================
//  SentryMesh sensor stream over Wi-Fi (UDP) - ESP32-S3
//  Same signals as sensor_stream.ino (mic GPIO4 + piezo GPIO5, both ADC1, 4 kHz each), sent as UDP
//  packets to the laptop, where ml/live_mic_bridge.py --udp <port> runs the models and publishes MQTT.
//  The USB firmware (../sensor_stream/sensor_stream.ino) stays the fallback.
//
//  Setup: copy secrets.example.h to secrets.h and fill in SSID, password, laptop IP, UDP port.
//  Arduino IDE: Board = ESP32S3 Dev Module (esp32 core 3.x; 2.x also compiles). USB is only for flashing and
//  the debug log (Serial Monitor at 115200 is fine here: the data goes over Wi-Fi).
//
//  Packet format (binary, little-endian, 806 bytes, one UDP datagram):
//    0xA5 0x5A, uint32 seq, then BLOCK=200 pairs of uint16: mic, piezo, mic, piezo, ...   (50 ms of samples)
//  seq increases by 1 per 200-sample block, also for blocks that could not be sent (Wi-Fi down, buffers full),
//  so the laptop sees every loss as a sequence gap. seq restarts at 0 after a reset.
//
//  Timing: a hardware timer fires at 4 kHz; its ISR wakes a top-priority sampling task pinned to core 1
//  (Wi-Fi runs on core 0), which reads both pins. Sending happens in loop() from a queue of finished
//  blocks, so Wi-Fi stalls never delay sampling; if all buffers are full, a block is dropped (seq still advances).
//
//  Onboard LED: blinking = connecting to Wi-Fi, solid = streaming (connected and packets going out).
// =====================================================================
#include <WiFi.h>
#include <WiFiUdp.h>
#include "secrets.h"

const int MIC_PIN   = 4;
const int PIEZO_PIN = 5;
const uint32_t FS   = 4000;              // samples per second per channel
const int BLOCK     = 200;               // samples per packet (50 ms)
const int PKT_LEN   = 2 + 4 + BLOCK * 4; // 806 bytes
const int NSLOTS    = 16;                // 0.8 s of buffering for Wi-Fi hiccups

#ifdef RGB_BUILTIN
const int LED_PIN = RGB_BUILTIN;         // ESP32-S3 DevKit: RGB LED, digitalWrite works on it
#else
const int LED_PIN = 2;                   // change if your board's LED is elsewhere
#endif

static uint8_t slots[NSLOTS][PKT_LEN];
static QueueHandle_t freeQ, readyQ;
static TaskHandle_t samplerTask;
static hw_timer_t *timer = nullptr;
static volatile uint32_t blocksDropped = 0;   // full buffers (sampler side)
static uint32_t sendFailed = 0, sent = 0;

WiFiUDP udp;
IPAddress laptop;

void ARDUINO_ISR_ATTR onTimer() {
  BaseType_t woken = pdFALSE;
  vTaskNotifyGiveFromISR(samplerTask, &woken);
  if (woken) portYIELD_FROM_ISR();
}

// One sample pair per timer tick; each tick is one notification (pdFALSE), so a late wake catches up.
void samplerLoop(void *) {
  uint32_t seq = 0;
  int slot = -1, n = 0;
  for (;;) {
    ulTaskNotifyTake(pdFALSE, portMAX_DELAY);
    uint16_t m = analogRead(MIC_PIN);
    uint16_t p = analogRead(PIEZO_PIN);
    if (n == 0) {                                   // start of a block: take a free buffer if there is one
      int s;
      slot = (xQueueReceive(freeQ, &s, 0) == pdTRUE) ? s : -1;
    }
    if (slot >= 0) {
      uint8_t *b = slots[slot] + 6 + n * 4;
      b[0] = m & 0xFF; b[1] = m >> 8; b[2] = p & 0xFF; b[3] = p >> 8;
    }
    if (++n == BLOCK) {
      if (slot >= 0) {
        uint8_t *h = slots[slot];
        h[0] = 0xA5; h[1] = 0x5A;
        h[2] = seq & 0xFF; h[3] = (seq >> 8) & 0xFF; h[4] = (seq >> 16) & 0xFF; h[5] = seq >> 24;
        xQueueSend(readyQ, &slot, 0);              // cannot fail: at most NSLOTS slots exist
      } else {
        blocksDropped++;
      }
      seq++;
      n = 0;
    }
  }
}

void startTimer() {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  timer = timerBegin(1000000);                      // 1 MHz tick
  timerAttachInterrupt(timer, &onTimer);
  timerAlarm(timer, 1000000 / FS, true, 0);         // every 250 us, auto-reload
#else
  timer = timerBegin(0, 80, true);                  // 80 MHz / 80 = 1 MHz
  timerAttachInterrupt(timer, &onTimer, true);
  timerAlarmWrite(timer, 1000000 / FS, true);
  timerAlarmEnable(timer);
#endif
}

void wifiConnect() {
  WiFi.disconnect(true);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);                             // no modem sleep: steady latency
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("Connecting to %s ...\n", WIFI_SSID);
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);
  laptop.fromString(LAPTOP_IP);

  freeQ = xQueueCreate(NSLOTS, sizeof(int));
  readyQ = xQueueCreate(NSLOTS, sizeof(int));
  for (int i = 0; i < NSLOTS; i++) xQueueSend(freeQ, &i, 0);

  wifiConnect();
  xTaskCreatePinnedToCore(samplerLoop, "sampler", 4096, nullptr, configMAX_PRIORITIES - 1, &samplerTask, 1);
  startTimer();                                     // sampling runs from now on, with or without Wi-Fi
}

void loop() {
  static uint32_t lastLed = 0, lastSent = 0, lastLog = 0, downSince = 0;
  static bool ledOn = false, wasUp = false;
  uint32_t now = millis();
  bool up = WiFi.status() == WL_CONNECTED;

  if (up && !wasUp) Serial.printf("Wi-Fi up, IP %s -> %s:%d\n", WiFi.localIP().toString().c_str(), LAPTOP_IP, UDP_PORT);
  if (!up && wasUp) Serial.println("Wi-Fi lost, reconnecting");
  wasUp = up;
  if (up) {
    downSince = 0;
  } else if (downSince == 0) {
    downSince = now | 1;
  } else if (now - downSince > 15000) {             // auto-reconnect has not worked for 15 s: start over
    wifiConnect();
    downSince = now | 1;
  }

  // Send every finished block (or drop it while Wi-Fi is down); return the buffer either way.
  int slot;
  while (xQueueReceive(readyQ, &slot, pdMS_TO_TICKS(5)) == pdTRUE) {
    if (up) {
      bool ok = udp.beginPacket(laptop, UDP_PORT) && udp.write(slots[slot], PKT_LEN) == PKT_LEN && udp.endPacket();
      if (ok) { sent++; lastSent = now; } else sendFailed++;
    }
    xQueueSend(freeQ, &slot, 0);
  }

  bool streaming = up && now - lastSent < 500;
  if (streaming) {
    if (!ledOn) { digitalWrite(LED_PIN, HIGH); ledOn = true; }
  } else if (now - lastLed >= 250) {                // blink 2 Hz while connecting / not sending
    lastLed = now;
    ledOn = !ledOn;
    digitalWrite(LED_PIN, ledOn ? HIGH : LOW);
  }

  if (now - lastLog >= 10000) {
    lastLog = now;
    Serial.printf("wifi %s rssi %d dBm  sent %lu  send_failed %lu  buffer_full_drops %lu\n", up ? "up" : "down",
                  up ? WiFi.RSSI() : 0, (unsigned long)sent, (unsigned long)sendFailed, (unsigned long)blocksDropped);
  }
}
