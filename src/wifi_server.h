// WiFi STA + TCP 服务器封装：非阻塞地等 WiFi 连接与客户端接入，按行切分命令进 8 深环形队列。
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
    int getDisconnectCount() const { return _disconnectCount; }

private:
    WiFiServer* _server = nullptr;
    WiFiClient _client;
    String _rxBuffer;
    bool _connected = false;
    bool _wifiOk = false;
    int _disconnectCount = 0;  // 累计断连次数，可通过 getDisconnectCount() 外部查询
    unsigned long _lastAcceptAttempt = 0;
    static const unsigned long ACCEPT_INTERVAL_MS = 1000;

    // 命令队列：TCP 一个包可能含多条命令，环形队列避免丢失
    static const int CMD_QUEUE_SIZE = 8;
    String _cmdQueue[CMD_QUEUE_SIZE];
    int _cmdQueueHead = 0;
    int _cmdQueueTail = 0;
    int _cmdQueueCount = 0;

    void _acceptClient();
    void _readCommands();
};

extern WifiServer wifiServer;

#endif
