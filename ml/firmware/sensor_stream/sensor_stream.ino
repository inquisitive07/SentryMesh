// =====================================================================
//  SentryMesh sensor stream - ESP32-S3
//  Streams the mic (GPIO4) and piezo (GPIO5) at 4 kHz to the laptop over USB.
//  The laptop script ml/live_mic_bridge.py reads this, classifies, and sends
//  alerts to the backend/dashboard.
//
//  Arduino IDE: Board = ESP32S3 Dev Module, USB CDC On Boot = Enabled.
//  Do NOT open the Serial Monitor while the bridge is running (only one program
//  can use the port). Close the Serial Monitor before starting the bridge.
//
//  Packet format (binary, little-endian):
//    0xA5 0x5A  then BLOCK pairs of uint16: mic, piezo, mic, piezo, ...
// =====================================================================

const int MIC_PIN   = 4;
const int PIEZO_PIN = 5;
const int FS        = 4000;            // samples per second per channel
const int BLOCK     = 200;             // samples per packet (50 ms)
const unsigned long PERIOD_US = 1000000UL / FS;

uint8_t packet[2 + BLOCK * 4];

void setup() {
  Serial.begin(921600);                // native USB ignores the number, but keep it high
  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);
  packet[0] = 0xA5;
  packet[1] = 0x5A;
}

void loop() {
  unsigned long next = micros();
  int idx = 2;
  for (int i = 0; i < BLOCK; i++) {
    while ((long)(micros() - next) < 0) { }   // wait for the next sample time
    next += PERIOD_US;
    uint16_t m = analogRead(MIC_PIN);
    uint16_t p = analogRead(PIEZO_PIN);
    packet[idx++] = m & 0xFF;  packet[idx++] = m >> 8;
    packet[idx++] = p & 0xFF;  packet[idx++] = p >> 8;
  }
  Serial.write(packet, sizeof(packet));
}
