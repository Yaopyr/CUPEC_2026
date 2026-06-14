#ifndef WIFI_SERVER_H
#define WIFI_SERVER_H

#include <WiFi.h>
#include <Arduino.h>
#include "config.h"

class WifiServer
{
public:
    void begin(const char* ssid, const char* password, uint16_t port);
    void reconfigure(const char* ssid, const char* password, uint16_t port);
    void update();
    void send(const char* data);
    String readCommand();
    bool isClientConnected();
    bool isWiFiConnected() const;

private:
    WiFiServer* _server = nullptr;
    WiFiClient _client;
    String _rxBuffer;
    bool _connected = false;
    bool _wifiOk = false;
    unsigned long _lastAcceptAttempt = 0;
    static const unsigned long ACCEPT_INTERVAL_MS = 1000;

    void _acceptClient();
    void _readCommands();
};

extern WifiServer wifiServer;

#endif
