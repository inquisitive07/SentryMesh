// =====================================================================
//  SentryMesh sensor stream over Wi-Fi (UDP or TCP) - ESP32-S3
//  Same signals as sensor_stream.ino (mic GPIO4 + piezo GPIO5, both ADC1, 4 kHz each), sent over Wi-Fi to the
//  laptop, where ml/live_mic_bridge.py --udp 5005 (or --tcp 5005) runs the models and publishes MQTT.
//  The USB firmware (../sensor_stream/sensor_stream.ino) stays the fallback.
//
//  Setup: copy secrets.example.h to secrets.h and fill in SSID, password, port and the link mode.
//  Arduino IDE: Board = ESP32S3 Dev Module (esp32 core 3.x; 2.x also compiles), USB CDC On Boot = Enabled
//  (for the debug log). Serial Monitor at 115200 is fine here: the data goes over Wi-Fi.
//
//  Packet format (binary, little-endian, 806 bytes):
//    0xA5 0x5A, uint32 seq, then BLOCK=200 pairs of uint16: mic, piezo, mic, piezo, ...   (50 ms of samples)
//  UDP: one packet per datagram. TCP: packets back to back on the stream.
//  seq increases by 1 per 200-sample block, also for blocks that could not be sent (Wi-Fi down, buffers full),
//  so the laptop sees every loss as a sequence gap. seq restarts at 0 after a reset.
//
//  Link modes (secrets.h LINK_MODE):
//    LINK_UDP_BROADCAST (default): send to the subnet broadcast address (from localIP and subnetMask). The bridge
//      answers with the 4-byte datagram "SMGW"; from then on packets go unicast to that address (Wi-Fi unicast is
//      acknowledged and retried, broadcast is not). No "SMGW" for 10 s -> back to broadcast.
//    LINK_UDP_UNICAST: UDP to the fixed LAPTOP_IP.
//    LINK_TCP: TCP client to LAPTOP_IP; if LAPTOP_IP is "", broadcast "SMHI" once a second until a bridge
//      answers "SMGW", then connect to it. Reconnects automatically.
//
//  Timing: a hardware timer fires at 4 kHz; its ISR wakes a top-priority sampling task pinned to core 1
//  (Wi-Fi runs on core 0), which reads both pins. Sending happens in loop() from a queue of finished
//  blocks, so Wi-Fi stalls never delay sampling; if all buffers are full, a block is dropped (seq still advances).
//
//  Onboard LED: blinking = connecting / not sending, solid = streaming.
// =====================================================================
#include <WiFi.h>
#include <WiFiUdp.h>

#define LINK_UDP_BROADCAST 1
#define LINK_UDP_UNICAST   2
#define LINK_TCP           3
#include "secrets.h"

#ifndef LINK_PORT
#ifdef UDP_PORT
#define LINK_PORT UDP_PORT                 // older secrets.h
#else
#define LINK_PORT 5005
#endif
#endif
#ifndef LINK_MODE
#define LINK_MODE LINK_UDP_BROADCAST
#endif
#ifndef LAPTOP_IP
#define LAPTOP_IP ""
#endif
#ifndef BROADCAST_ONLY
#define BROADCAST_ONLY 0
#endif

const int MIC_PIN   = 4;
const int PIEZO_PIN = 5;
const uint32_t FS   = 4000;              // samples per second per channel
const int BLOCK     = 200;               // samples per packet (50 ms)
const int PKT_LEN   = 2 + 4 + BLOCK * 4; // 806 bytes
const int NSLOTS    = 16;                // 0.8 s of buffering for Wi-Fi hiccups
const uint32_t GW_TIMEOUT_MS = 10000;    // UDP: no bridge reply for this long -> back to broadcast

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

WiFiUDP udp;          // data (UDP modes) and discovery replies (all modes)
WiFiClient tcp;
IPAddress target;     // where packets go now
bool targetKnown = false, unicastToBridge = false;
uint32_t lastGwReply = 0;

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

IPAddress broadcastAddr() {
  IPAddress ip = WiFi.localIP(), m = WiFi.subnetMask(), b;
  for (int i = 0; i < 4; i++) b[i] = (ip[i] & m[i]) | (~m[i] & 0xFF);
  return b;
}

bool fixedLaptop() { return strlen(LAPTOP_IP) > 0; }

void wifiConnect() {
  WiFi.disconnect(true);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);                             // no modem sleep: steady latency
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("Connecting to %s ...\n", WIFI_SSID);
}

// Called each time Wi-Fi comes up: (re)open the UDP socket and choose the first target.
void onWifiUp() {
  udp.stop();
  udp.begin(LINK_PORT);                             // bound, so the bridge's "SMGW" replies come back to us
  unicastToBridge = false;
  if (LINK_MODE == LINK_UDP_BROADCAST) {
    target = broadcastAddr(); targetKnown = true;
  } else if (fixedLaptop()) {
    target.fromString(LAPTOP_IP); targetKnown = true;
  } else {
    targetKnown = false;                            // TCP without LAPTOP_IP: discover first
  }
  Serial.printf("Wi-Fi up, IP %s, mode %s, port %d, first target %s\n", WiFi.localIP().toString().c_str(),
                LINK_MODE == LINK_TCP ? "TCP" : LINK_MODE == LINK_UDP_UNICAST ? "UDP unicast" : "UDP broadcast",
                LINK_PORT, targetKnown ? target.toString().c_str() : "(discovering)");
}

// "SMGW" replies from the bridge: switch to unicast (UDP broadcast mode) or learn the TCP server address.
void pollReplies(uint32_t now) {
  int n;
  while ((n = udp.parsePacket()) > 0) {
    char b[8] = {0};
    udp.read(b, sizeof(b) - 1);
    if (n != 4 || memcmp(b, "SMGW", 4) != 0) continue;
    IPAddress gw = udp.remoteIP();
    lastGwReply = now;
    if (LINK_MODE == LINK_UDP_BROADCAST && !BROADCAST_ONLY && (!unicastToBridge || target != gw)) {
      target = gw; unicastToBridge = true;
      Serial.printf("Bridge found at %s: sending unicast\n", gw.toString().c_str());
    } else if (LINK_MODE == LINK_TCP && !fixedLaptop() && !targetKnown) {
      target = gw; targetKnown = true;
      Serial.printf("Bridge found at %s: connecting TCP\n", gw.toString().c_str());
    }
  }
  if (LINK_MODE == LINK_UDP_BROADCAST && unicastToBridge && now - lastGwReply > GW_TIMEOUT_MS) {
    unicastToBridge = false;
    target = broadcastAddr();
    Serial.println("No reply from the bridge for 10 s: back to broadcast");
  }
}

// TCP: keep a connection (non-fatal if it fails; sampling goes on and seq advances).
void tcpMaintain(uint32_t now) {
  static uint32_t lastTry = 0, lastHello = 0;
  if (tcp.connected()) return;
  if (!targetKnown) {                               // discovery: broadcast "SMHI" once a second
    if (now - lastHello >= 1000) {
      lastHello = now;
      udp.beginPacket(broadcastAddr(), LINK_PORT); udp.write((const uint8_t *)"SMHI", 4); udp.endPacket();
    }
    return;
  }
  if (now - lastTry < 2000) return;
  lastTry = now;
  tcp.stop();
  if (tcp.connect(target, LINK_PORT, 1000)) {      // blocks up to 1 s; the 16-slot queue covers 0.8 s
    tcp.setNoDelay(true);
    Serial.printf("TCP connected to %s:%d\n", target.toString().c_str(), LINK_PORT);
  } else if (!fixedLaptop()) {
    targetKnown = false;                            // bridge gone or moved: discover again
  }
}

bool sendBlock(const uint8_t *buf) {
  if (LINK_MODE == LINK_TCP) {
    if (!tcp.connected()) return false;
    if (tcp.write(buf, PKT_LEN) == PKT_LEN) return true;
    tcp.stop();                                     // partial write: close; the bridge resyncs on the next header
    return false;
  }
  return udp.beginPacket(target, LINK_PORT) && udp.write(buf, PKT_LEN) == PKT_LEN && udp.endPacket();
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);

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

  if (up && !wasUp) onWifiUp();
  if (!up && wasUp) { Serial.println("Wi-Fi lost, reconnecting"); tcp.stop(); }
  wasUp = up;
  if (up) {
    downSince = 0;
    pollReplies(now);
    if (LINK_MODE == LINK_TCP) tcpMaintain(now);
  } else if (downSince == 0) {
    downSince = now | 1;
  } else if (now - downSince > 15000) {             // auto-reconnect has not worked for 15 s: start over
    wifiConnect();
    downSince = now | 1;
  }

  // Send every finished block (or drop it while there is no link); return the buffer either way.
  int slot;
  while (xQueueReceive(readyQ, &slot, pdMS_TO_TICKS(5)) == pdTRUE) {
    if (up && targetKnown) {
      if (sendBlock(slots[slot])) { sent++; lastSent = now; } else sendFailed++;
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
    Serial.printf("wifi %s rssi %d dBm  target %s%s  sent %lu  send_failed %lu  buffer_full_drops %lu\n",
                  up ? "up" : "down", up ? WiFi.RSSI() : 0, targetKnown ? target.toString().c_str() : "-",
                  LINK_MODE == LINK_TCP ? (tcp.connected() ? " (tcp)" : " (tcp down)") : (unicastToBridge ? " (unicast)" : ""),
                  (unsigned long)sent, (unsigned long)sendFailed, (unsigned long)blocksDropped);
  }
}
