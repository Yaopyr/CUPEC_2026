#ifndef BLE_H
#define BLE_H

#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLECharacteristic.h>
#include <BLE2902.h>

void BLE_init(const char* deviceName);
void BLE_sendLine(const char* data);
void BLE_sendStr(const char* data, unsigned long interval);
void BLE_sendNum(int number, unsigned long interval);
String BLE_getCommand();
bool BLE_isSubscribed();

#endif
