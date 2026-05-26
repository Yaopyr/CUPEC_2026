#include "BLE.h"

// 定义服务和特征的 UUID
const char *SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b";
const char *CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8";

// 指针变量
BLEServer *pServer = nullptr;
BLECharacteristic *pCharacteristic = nullptr;

// 服务器回调类
class MyServerCallbacks : public BLEServerCallbacks
{
public:
    void onConnect(BLEServer *pServer)
    {
        Serial.println("已连接！");
    }
    void onDisconnect(BLEServer *pServer)
    {
        Serial.println("连接断开！");
        // 重新开始广播，确保设备可被再次发现和连接
        BLEDevice::startAdvertising();
        Serial.println("已重新开始广播");
    }
};

// 特征回调类
class MyCharacteristicCallbacks : public BLECharacteristicCallbacks
{
public:
    String receivedData;
    void onWrite(BLECharacteristic *pCharacteristic)
    {
        std::string value = pCharacteristic->getValue();
        receivedData = String(value.c_str());
    }
};

// 特征回调对象指针
MyCharacteristicCallbacks *pCharacteristicCallbacks = nullptr;

// 初始化 BLE 设备
void BLE_init(const char *deviceName)
{
    Serial.begin(115200);
    BLEDevice::init(deviceName);
    pServer = BLEDevice::createServer();
    pServer->setCallbacks(new MyServerCallbacks());
    BLEService *pService = pServer->createService(SERVICE_UUID);
    pCharacteristic = pService->createCharacteristic(
        CHARACTERISTIC_UUID,
        BLECharacteristic::PROPERTY_READ | BLECharacteristic::PROPERTY_WRITE | BLECharacteristic::PROPERTY_NOTIFY);
    pCharacteristicCallbacks = new MyCharacteristicCallbacks();
    pCharacteristic->setCallbacks(pCharacteristicCallbacks);
    pService->start();
    BLEAdvertising *pAdvertising = BLEDevice::getAdvertising();
    pAdvertising->addServiceUUID(SERVICE_UUID);
    pAdvertising->setScanResponse(true);
    pAdvertising->setMinPreferred(0x06);
    BLEDevice::startAdvertising();
    Serial.println("等待客户端连接....");
}

// 发送字符串或数字，并自动换行
void BLE_sendStr(const char* data, unsigned long interval) {
    static unsigned long lastNotifyTime = 0;
    if (pServer->getConnectedCount() > 0 && (millis() - lastNotifyTime >= interval)) {
        // 拼接换行符
        String dataWithNewline = String(data);
        pCharacteristic->setValue(dataWithNewline.c_str());
        pCharacteristic->notify();
        lastNotifyTime = millis(); // 更新最后通知时间
    }
}

// 重载 BLE_send 函数，用于发送数字
void BLE_sendNum(int number, unsigned long interval) {
    static unsigned long lastNotifyTime = 0;
    if (pServer->getConnectedCount() > 0 && (millis() - lastNotifyTime >= interval)) {
        // 将数字转换为字符串并添加换行符
        String numberString = String(number) + "\r";
        pCharacteristic->setValue(numberString.c_str());
        pCharacteristic->notify();
        lastNotifyTime = millis(); // 更新最后通知时间
    }
}

// 接收并返回数据
String BLE_receiveAndReturnData()
{
    String receivedData = "";
    if (pCharacteristicCallbacks && pCharacteristicCallbacks->receivedData.length() > 0)
    {
        receivedData = pCharacteristicCallbacks->receivedData;
        pCharacteristic->setValue(receivedData.c_str());
        pCharacteristic->notify();
        pCharacteristicCallbacks->receivedData = "";
    }
    return receivedData;
}