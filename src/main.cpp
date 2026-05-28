#include <Arduino.h>
#include "config.h"
#include "sensor.h"
#include "filter.h"
#include "display.h"
#include "button.h"
#include "BLE.h"
#include "stepper.h"
#include "scanner.h"

// ==================== 全局对象 ====================
static Stepper motorX(MOTOR_X_EN, MOTOR_X_STEP, MOTOR_X_DIR, MOTOR_LEDC_CH_X);
static Stepper motorY(MOTOR_Y_EN, MOTOR_Y_STEP, MOTOR_Y_DIR, MOTOR_LEDC_CH_Y);
static Stepper motorZ(MOTOR_Z_EN, MOTOR_Z_STEP, MOTOR_Z_DIR, MOTOR_LEDC_CH_Z);
static Scanner scanner;

// ==================== 全局状态变量 ====================
static bool           noiseEnabled = true;
static float          currentField = 0.0f;
static unsigned long  systemStartTime = 0;

// ==================== 定时控制变量 ====================
static unsigned long  lastSampleTime = 0;
static unsigned long  lastDisplayTime = 0;
static unsigned long  lastTransmitTime = 0;

// ==================== 串口命令缓冲区 ====================
static String serialCmdBuf;

static void transmitData(float fieldValue, bool filterStatus, unsigned long runtime)
{
    char dataStr[64];
    snprintf(dataStr, sizeof(dataStr), "B=%.3fGs F=%d T=%lus",
             fieldValue, filterStatus ? 1 : 0, runtime);

    BLE_sendStr(dataStr, 0);
    Serial.println(dataStr);
}

static void processIncomingCommand(const String& cmd)
{
    if (cmd.length() > 0)
    {
        scanner.processCommand(cmd);
    }
}

void setup()
{
    Serial.begin(115200);
    delay(500);

    BLE_init("CUPEC-TMR-Meter");

    sensor.begin();
    if (!sensor.isConnected())
    {
        while (1)
        {
            delay(500);
        }
    }

    filter.begin();
    filter.setEnabled(true);
    noiseEnabled = true;

    display.begin();

    noiseButton.begin();

    // 初始化步进电机
    motorX.begin();
    motorY.begin();
    motorZ.begin();

    // 初始化扫描控制器
    scanner.begin(&motorX, &motorY, &motorZ);
    scanner.setSpeed(MOTOR_DEFAULT_FREQ_HZ);

    systemStartTime = millis();

    Serial.println(F("CUPEC 2026 TMR Magnetometer Ready"));
    Serial.println(F("Commands: scan_point, scan_line, home, move, stop, config"));
}

void loop()
{
    noiseButton.update();
    if (noiseButton.consumeToggle())
    {
        noiseEnabled = !noiseEnabled;
        filter.setEnabled(noiseEnabled);
    }

    // ==================== 串口命令接收 ====================
    while (Serial.available() > 0)
    {
        char c = Serial.read();
        if (c == '\n' || c == '\r')
        {
            if (serialCmdBuf.length() > 0)
            {
                processIncomingCommand(serialCmdBuf);
                serialCmdBuf = "";
            }
        }
        else
        {
            serialCmdBuf += c;
        }
    }

    // ==================== BLE命令接收 ====================
    String bleCmd = BLE_getCommand();
    processIncomingCommand(bleCmd);

    // ==================== 传感器数据采集 ====================
    unsigned long now = millis();
    if (now - lastSampleTime >= FILTER_SAMPLE_INTERVAL_MS)
    {
        lastSampleTime = now;
        float rawField = sensor.readMagneticField();
        currentField = filter.update(rawField);
    }

    // ==================== 电机状态更新（非阻塞） ====================
    motorX.update();
    motorY.update();
    motorZ.update();

    // ==================== 扫描数据发送（含SCAN,DONE） ====================
    while (scanner.hasScanData())
    {
        String scanLine = scanner.popScanData();
        BLE_sendLine(scanLine.c_str());
    }

    // ==================== 扫描模式 ====================
    if (scanner.isScanning())
    {
        scanner.setFieldValue(currentField);
        scanner.update();

        // 扫描状态OLED显示
        if (now - lastDisplayTime >= DISPLAY_REFRESH_MS)
        {
            lastDisplayTime = now;
            float prog = scanner.getProgress();
            float cx = scanner.getCurrentX();
            float cy = scanner.getCurrentY();
            display.updateScan(prog, cx, cy, currentField);
        }
    }
    else
    {
        // ==================== 普通模式 ====================
        unsigned long runtimeSec = (now - systemStartTime) / 1000;

        if (now - lastTransmitTime >= DATA_SEND_INTERVAL_MS)
        {
            lastTransmitTime = now;
            transmitData(currentField, noiseEnabled, runtimeSec);
        }

        if (now - lastDisplayTime >= DISPLAY_REFRESH_MS)
        {
            lastDisplayTime = now;
            display.update(runtimeSec, currentField, noiseEnabled);
        }
    }
}
