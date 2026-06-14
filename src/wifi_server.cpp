#include "wifi_server.h"

WifiServer wifiServer;

void WifiServer::begin(const char* ssid, const char* password, uint16_t port)
{
    _connected = false;
    _wifiOk = false;
    _lastAcceptAttempt = 0;

    delete _server;
    _server = new WiFiServer(port);

    WiFi.mode(WIFI_STA);
    WiFi.begin(ssid, password);
}

void WifiServer::reconfigure(const char* ssid, const char* password, uint16_t port)
{
    if (_connected)
    {
        _client.stop();
        _connected = false;
    }
    begin(ssid, password, port);
}

void WifiServer::update()
{
    // 非阻塞 WiFi 状态检查
    if (!_wifiOk && WiFi.status() == WL_CONNECTED)
    {
        _wifiOk = true;
        _server->begin();
        Serial.print("WiFi connected. IP: ");
        Serial.println(WiFi.localIP());
        Serial0.print("WiFi connected. IP: ");
        Serial0.println(WiFi.localIP());
    }

    _acceptClient();
    _readCommands();
}

void WifiServer::_acceptClient()
{
    if (!_wifiOk) return;
    if (millis() - _lastAcceptAttempt < ACCEPT_INTERVAL_MS) return;
    _lastAcceptAttempt = millis();

    if (!_connected)
    {
        _client = _server->available();
        if (_client)
        {
            _connected = true;
            Serial.print("TCP client connected: ");
            Serial.println(_client.remoteIP());
            Serial0.print("TCP client connected: ");
            Serial0.println(_client.remoteIP());
            _client.println("CUPEC 2026 TMR Magnetometer Ready");
        }
    }
}

void WifiServer::_readCommands()
{
    if (!_connected) return;

    if (!_client.connected())
    {
        _client.stop();
        _connected = false;
        Serial.println("TCP client disconnected");
        Serial0.println("TCP client disconnected");
        return;
    }

    while (_client.available() > 0)
    {
        char c = _client.read();
        if (c == '\n' || c == '\r')
        {
            if (_rxBuffer.length() > 0)
            {
                // 命令完整，留给 readCommand() 消费
                // 不再继续读，防止同一帧内多条命令导致缓冲区争抢
                break;
            }
        }
        else
        {
            _rxBuffer += c;
        }
    }
}

void WifiServer::send(const char* data)
{
    if (!_connected || !_client.connected()) return;
    _client.println(data);
}

String WifiServer::readCommand()
{
    String cmd = _rxBuffer;
    _rxBuffer = "";
    return cmd;
}

bool WifiServer::isClientConnected()
{
    return _connected && _client.connected();
}

bool WifiServer::isWiFiConnected() const
{
    return _wifiOk;
}
