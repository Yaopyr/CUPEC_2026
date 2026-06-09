#include <Arduino.h>
#include "config.h"
#include "sensor.h"
#include "filter.h"
#include "display.h"
#include "button.h"
#include "BLE.h"
#include "stepper.h"
#include "scanner.h"

static Stepper motorX(MOTOR_X_EN, MOTOR_X_STEP, MOTOR_X_DIR, MOTOR_LEDC_CH_X);
static Stepper motorY(MOTOR_Y_EN, MOTOR_Y_STEP, MOTOR_Y_DIR, MOTOR_LEDC_CH_Y);
static Stepper motorZ(MOTOR_Z_EN, MOTOR_Z_STEP, MOTOR_Z_DIR, MOTOR_LEDC_CH_Z);
static Scanner scanner;

static bool           noiseEnabled = true;
static float          currentField = 0.0f;
static unsigned long  systemStartTime = 0;
static unsigned long  lastSampleTime = 0;
static unsigned long  lastDisplayTime = 0;
static unsigned long  lastTransmitTime = 0;
static String         serialCmdBuf;

static void transmitData(float fieldValue, bool filterStatus, unsigned long runtime)
{
    char dataStr[64];
    snprintf(dataStr, sizeof(dataStr), "B=%.3fGs F=%d T=%lus",
             fieldValue, filterStatus ? 1 : 0, runtime);
    BLE_sendStr(dataStr, 0);
    Serial.println(dataStr);
    Serial0.println(dataStr);
}

static void processIncomingCommand(const String& cmd)
{
    if (cmd.length() > 0)
        scanner.processCommand(cmd);
}

void setup()
{
    Serial.begin(115200);
    Serial0.begin(115200, SERIAL_8N1, 44, 43);  // UART0 硬件串口 (COM口)
    delay(500);

    BLE_init("CUPEC-TMR-Meter");

    sensor.begin();
    if (!sensor.isConnected())
    {
        Serial.println(F("ERROR: ADS1115 not found! Check I2C wiring (GPIO9=SDA, GPIO10=SCL)."));
        Serial0.println(F("ERROR: ADS1115 not found! Check I2C wiring (GPIO9=SDA, GPIO10=SCL)."));
        Serial.println(F("System halted."));
        Serial0.println(F("System halted."));
        while (1) { delay(500); }
    }

    filter.begin();
    filter.setEnabled(true);
    noiseEnabled = true;

    display.begin();
    noiseButton.begin();

    motorX.begin();
    motorY.begin();
    motorY.invertDirection(true);
    motorZ.begin();

    scanner.begin(&motorX, &motorY, &motorZ);
    scanner.setSpeed(MOTOR_DEFAULT_FREQ_HZ);

    systemStartTime = millis();

    Serial.println(F("CUPEC 2026 TMR Magnetometer Ready"));
    Serial0.println(F("CUPEC 2026 TMR Magnetometer Ready"));
    Serial.println(F("Commands: scan_point, scan_line, home, move, stop, config"));
    Serial0.println(F("Commands: scan_point, scan_line, home, move, stop, config"));
}

void loop()
{
    noiseButton.update();
    if (noiseButton.consumeToggle())
    {
        noiseEnabled = !noiseEnabled;
        filter.setEnabled(noiseEnabled);
    }

    // 串口命令 (USB CDC)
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

    // 串口命令 (UART0 COM口)
    while (Serial0.available() > 0)
    {
        char c = Serial0.read();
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

    // BLE命令
    String bleCmd = BLE_getCommand();
    processIncomingCommand(bleCmd);

    // 传感器采集
    unsigned long now = millis();
    if (now - lastSampleTime >= FILTER_SAMPLE_INTERVAL_MS)
    {
        lastSampleTime = now;
        currentField = filter.update(sensor.readMagneticField());
    }

    // 电机更新
    motorX.update();
    motorY.update();
    motorZ.update();

    // 扫描数据发送
    while (scanner.hasScanData())
    {
        BLE_sendLine(scanner.popScanData().c_str());
    }

    // 扫描模式
    if (scanner.isScanning())
    {
        scanner.setFieldValue(currentField);
        scanner.update();

        if (now - lastDisplayTime >= DISPLAY_REFRESH_MS)
        {
            lastDisplayTime = now;
            display.updateScan(scanner.getProgress(),
                             scanner.getCurrentX(),
                             scanner.getCurrentY(),
                             currentField);
        }
    }
    else
    {
        // 普通模式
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
