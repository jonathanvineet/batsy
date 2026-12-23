// Batsy's lights: an ESP32 with two relays, answering on Wi-Fi at 192.168.1.70.
//   room light    D2 (GPIO 2):  /  (page with "status: ON|OFF", what batsy/home.py reads), /on, /off
//   printer light D4 (GPIO 4):  /p (same kind of page), /p/on, /p/off
// Wi-Fi sleep is OFF: with it on (the ESP32's default) replies took 0.3-15 s and claps felt broken.
// Wi-Fi: the network the board already remembers; if it has none, it opens "Batsy-Light": join it from a phone
// and pick the home Wi-Fi once (WiFiManager stores it).
#include <WiFi.h>
#include <WebServer.h>
#include <WiFiManager.h>

const int LIGHT = 2;  // D2
const int PRINTER = 4;  // D4
const bool ON_LEVEL = HIGH;  // swap to LOW if a relay switches on a low signal

WebServer server(80);
bool lit = false, plit = false;

void apply() {
  digitalWrite(LIGHT, lit ? ON_LEVEL : !ON_LEVEL);
  digitalWrite(PRINTER, plit ? ON_LEVEL : !ON_LEVEL);
}

void show(const char *name, bool on, const char *base) {
  server.send(200, "text/html",
              String("<html><body><h2>") + name + "</h2><p>status: <b>" + (on ? "ON" : "OFF") +
              "</b></p><p><a href='" + base + "/on'>on</a> | <a href='" + base + "/off'>off</a></p></body></html>");
}
void page() { show("Batsy light", lit, ""); }
void ppage() { show("Batsy printer light", plit, "/p"); }

void setup() {
  pinMode(LIGHT, OUTPUT);
  pinMode(PRINTER, OUTPUT);
  apply();
  WiFi.mode(WIFI_STA);
  WiFiManager wm;
  wm.setSTAStaticIPConfig(IPAddress(192, 168, 1, 70), IPAddress(192, 168, 1, 1), IPAddress(255, 255, 255, 0),
                          IPAddress(192, 168, 1, 1));
  wm.setConfigPortalTimeout(300);
  if (!wm.autoConnect("Batsy-Light")) ESP.restart();
  WiFi.setSleep(false);       // answer at once (the whole point of this firmware)
  WiFi.setAutoReconnect(true);
  server.on("/", page);
  server.on("/on", [] { lit = true; apply(); page(); });
  server.on("/off", [] { lit = false; apply(); page(); });
  server.on("/p", ppage);
  server.on("/p/on", [] { plit = true; apply(); ppage(); });
  server.on("/p/off", [] { plit = false; apply(); ppage(); });
  server.begin();
}

void loop() {
  server.handleClient();
  if (WiFi.status() != WL_CONNECTED) {  // the router restarted: back on by itself
    static unsigned long tried = 0;
    if (millis() - tried > 10000) { tried = millis(); WiFi.reconnect(); }
  }
}
