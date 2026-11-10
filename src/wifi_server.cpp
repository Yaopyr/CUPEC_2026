// WiFi/TCP 服务器实现：连接与客户端接入按节流轮询，收到的字节按行入队供主循环取用。
#include "wifi_server.h"

WifiServer wifiServer;

void WifiServer::begin(const char* ssid, const char* password, uint16_t port)
{
    _connected = false;
    _wifiOk = false;
    _lastAcceptAttempt = 0;
    _disconnectCount = 0;

    // 端口变更时需重建 server，否则新端口会被静默忽略
    if (_server)
    {
        _server->stop();
        delete _server;
    }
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
        _disconnectCount++;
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
                // 入队完整命令，继续读取后续数据
                if (_cmdQueueCount < CMD_QUEUE_SIZE)
                {
                    _cmdQueue[_cmdQueueHead] = _rxBuffer;
                    _cmdQueueHead = (_cmdQueueHead + 1) % CMD_QUEUE_SIZE;
                    _cmdQueueCount++;
                }
                _rxBuffer = "";
            }
        }
        else if (_rxBuffer.length() < 512)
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
    if (_cmdQueueCount > 0)
    {
        String cmd = _cmdQueue[_cmdQueueTail];
        _cmdQueueTail = (_cmdQueueTail + 1) % CMD_QUEUE_SIZE;
        _cmdQueueCount--;
        return cmd;
    }
    return "";  // 队列空则无命令；_rxBuffer 仅存未完成的半条数据不返回
}

bool WifiServer::isClientConnected()
{
    return _connected && _client.connected();
}

bool WifiServer::isWiFiConnected() const
{
    return _wifiOk;
}
