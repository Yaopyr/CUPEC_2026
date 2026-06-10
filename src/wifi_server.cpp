#include "wifi_server.h"

WifiServer wifiServer;

void WifiServer::begin(const char* ssid, const char* password, uint16_t port)
{
    _server = WiFiServer(port);
    _connected = false;
    _lastAcceptAttempt = 0;

    WiFi.mode(WIFI_STA);
    WiFi.begin(ssid, password);

    Serial.print("WiFi connecting");
    Serial0.print("WiFi connecting");
    unsigned long start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < 15000)
    {
        delay(500);
        Serial.print(".");
        Serial0.print(".");
    }

    if (WiFi.status() == WL_CONNECTED)
    {
        Serial.println();
        Serial0.println();
        Serial.print("WiFi connected. IP: ");
        Serial.println(WiFi.localIP());
        Serial0.print("WiFi connected. IP: ");
        Serial0.println(WiFi.localIP());
        _server.begin();
    }
    else
    {
        Serial.println("\nWiFi connection failed! Device works via Serial only.");
        Serial0.println("\nWiFi connection failed! Device works via Serial only.");
    }
}

void WifiServer::update()
{
    _acceptClient();
    _readCommands();
}

void WifiServer::_acceptClient()
{
    if (millis() - _lastAcceptAttempt < ACCEPT_INTERVAL_MS) return;
    _lastAcceptAttempt = millis();

    if (!_connected)
    {
        _client = _server.available();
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
            if (_rxBuffer.length() > 0) return;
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
