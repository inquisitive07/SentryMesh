// Copy this file to secrets.h (same folder) and fill in your values. secrets.h is gitignored.
// Use a 2.4 GHz network without a login page (e.g. a phone hotspot set to 2.4 GHz).
#pragma once

#define WIFI_SSID     "your-hotspot-name"
#define WIFI_PASSWORD "your-hotspot-password"
#define LAPTOP_IP     "192.168.43.100"   // laptop's IPv4 on that network (cmd: ipconfig)
#define UDP_PORT      5005               // same as: python live_mic_bridge.py --udp 5005
