#include "BLE.h"

const char *SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b";
const char *CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8";

BLEServer *pServer = nullptr;
BLECharacteristic *pCharacteristic = nullptr;
BLE2902 *pBLE2902 = nullptr;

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
        BLEDevice::startAdvertising();
        Serial.println("已重新开始广播");
    }
};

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

MyCharacteristicCallbacks *pCharacteristicCallbacks = nullptr;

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

    pBLE2902 = new BLE2902();
    pCharacteristic->addDescriptor(pBLE2902);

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

bool BLE_isSubscribed()
{
    if (!pBLE2902) return false;
    return pBLE2902->getNotifications();
}

void BLE_sendLine(const char *data)
{
    if (!BLE_isSubscribed()) return;

    pCharacteristic->setValue((uint8_t*)data, strlen(data));
    pCharacteristic->notify();
}

void BLE_sendStr(const char* data, unsigned long interval) {
    static unsigned long lastNotifyTime = 0;
    if (BLE_isSubscribed() && (millis() - lastNotifyTime >= interval)) {
        String dataWithNewline = String(data);
        pCharacteristic->setValue(dataWithNewline.c_str());
        pCharacteristic->notify();
        lastNotifyTime = millis();
    }
}

void BLE_sendNum(int number, unsigned long interval) {
    static unsigned long lastNotifyTime = 0;
    if (BLE_isSubscribed() && (millis() - lastNotifyTime >= interval)) {
        String numberString = String(number) + "\r";
        pCharacteristic->setValue(numberString.c_str());
        pCharacteristic->notify();
        lastNotifyTime = millis();
    }
}

String BLE_receiveAndReturnData()
{
    String receivedData = "";
    if (pCharacteristicCallbacks && pCharacteristicCallbacks->receivedData.length() > 0)
    {
        receivedData = pCharacteristicCallbacks->receivedData;
        pCharacteristicCallbacks->receivedData = "";
    }
    return receivedData;
}
