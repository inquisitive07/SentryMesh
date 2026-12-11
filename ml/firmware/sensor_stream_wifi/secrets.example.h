// Copy this file to secrets.h (same folder) and fill in your values. secrets.h is gitignored.
// Use a 2.4 GHz network without a login page (e.g. a phone hotspot set to 2.4 GHz).
#pragma once

#define WIFI_SSID     "your-hotspot-name"
#define WIFI_PASSWORD "your-hotspot-password"
#define LINK_PORT     5005               // same as: python live_mic_bridge.py --udp 5005 (or --tcp 5005)

// How packets reach the laptop:
//   LINK_UDP_BROADCAST (default): no laptop IP needed. Sends to the subnet broadcast address until the bridge
//                       answers, then unicast to the bridge's address (more reliable than broadcast).
//   LINK_UDP_UNICAST  : UDP to the fixed LAPTOP_IP below.
//   LINK_TCP          : TCP to LAPTOP_IP, or, if LAPTOP_IP is "", to the bridge found by broadcast discovery.
//                       Plan B if the bench test shows > 1% packet loss with UDP (bridge: --tcp 5005).
#define LINK_MODE     LINK_UDP_BROADCAST
#define LAPTOP_IP     ""                 // e.g. "192.168.43.100" (cmd: ipconfig); only for UNICAST / fixed TCP

// #define BROADCAST_ONLY 1               // LINK_UDP_BROADCAST: never switch to unicast (diagnostics only)
