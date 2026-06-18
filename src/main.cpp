#include <Arduino.h>
#include "config.h"
#include "stepper.h"
#include "sensor.h"
#include "filter.h"
#include "display.h"
#include "button.h"
#include "scanner.h"
#include "wifi_server.h"

// ── 硬件 ──
static Stepper motorScrew(MOTOR_SCREW_EN, MOTOR_SCREW_STEP,
                          MOTOR_SCREW_DIR, MOTOR_LEDC_CH_SCREW);
static Stepper motorRotary(MOTOR_ROTARY_EN, MOTOR_ROTARY_STEP,
                           MOTOR_ROTARY_DIR, MOTOR_LEDC_CH_ROTARY);

// ── 3 通道滤波 ──
static Filter filter1, filter2, filter3;
static bool noiseEnabled = true;
static Button noiseButton(BUTTON_NOISE_PIN);

// ── WiFi / Scanner ──
static WifiServer wifiServer;
static Scanner scanner;

// 滤波切换回调
static void onFilterToggle(bool enable)
{
    noiseEnabled = enable;
    filter1.setEnabled(enable);
    filter2.setEnabled(enable);
    filter3.setEnabled(enable);
}

void setup()
{
    // 1. 串口
    Serial.begin(SERIAL_BAUDRATE);
    delay(500);
    Serial.println();
    Serial.println(F("BOOT: Serial OK"));
    Serial.println();
    Serial.println(F("=== CUPEC 2026 3-Channel TMR Scanner ==="));

    // 2. 电机
    Serial.print(F("BOOT: Init motors...\n  "));
    motorScrew.begin();
    motorRotary.begin();
    Serial.println(F("motors OK"));

    // 3. 传感器
    Serial.print(F("BOOT: Init components...\n  sensor..."));
    sensor.begin();
    Serial.println(sensor.isConnected() ? F("OK") : F("FAIL"));

    // 4. 显示
    Serial.print(F("  display..."));
    display.begin();
    Serial.println(F("OK"));

    // 5. 滤波
    filter1.begin();
    filter2.begin();
    filter3.begin();

    // 6. 按键
    noiseButton.begin();

    // 7. 扫描器
    scanner.begin(&motorScrew, &motorRotary);
    scanner.setFilterToggleCb(onFilterToggle);

    // 8. WiFi (凭据非空才启动)
    scanner.setWifiReconfigureCb([](const char* ssid, const char* pass, uint16_t port) {
        wifiServer.reconfigure(ssid, pass, port);
    });
    if (strlen(WIFI_FALLBACK_SSID) > 0)
    {
        Serial.print(F("BOOT: Init WiFi...\n  "));
        wifiServer.begin(WIFI_FALLBACK_SSID, WIFI_FALLBACK_PASSWORD,
                         WIFI_TCP_PORT);
    }

    Serial.println(F("System ready."));
}

void loop()
{
    static unsigned long lastSampleMs = 0;
    unsigned long now = millis();
    static unsigned long startMs = now;

    motorScrew.update();
    motorRotary.update();

    // ── 传感器采样 ──
    if (now - lastSampleMs >= FILTER_SAMPLE_INTERVAL_MS)
    {
        lastSampleMs = now;

        float raw[3];
        sensor.readAllFields(raw);

        float b1 = filter1.update(raw[0]);
        float b2 = filter2.update(raw[1]);
        float b3 = filter3.update(raw[2]);

        scanner.setFieldValues(b1, b2, b3);
    }

    // ── 扫描器更新 ──
    scanner.update();

    unsigned long runtimeSec = (now - startMs) / 1000;
    float screwMm = scanner.getCurrentScrewMm();
    float rotaryDeg = scanner.getCurrentRotaryDeg();

    // ── 显示更新 ──
    if (scanner.isScanning())
    {
        display.updateScan(scanner.getProgress(), screwMm, rotaryDeg,
                           filter1.getFilteredValue(),
                           filter2.getFilteredValue(),
                           filter3.getFilteredValue());
    }
    else
    {
        display.update(runtimeSec,
                       filter1.getFilteredValue(),
                       filter2.getFilteredValue(),
                       filter3.getFilteredValue(),
                       noiseEnabled, screwMm, rotaryDeg);
    }

    // ── 扫描数据输出（由 scanner 缓冲区产出） ──
    while (scanner.hasOutputData())
    {
        String line = scanner.popOutputData();
        Serial.println(line);
        wifiServer.send(line.c_str());
    }

    // ── 空闲数据输出 ──
    if (!scanner.isScanning())
    {
        static unsigned long lastIdleMs = 0;
        if (now - lastIdleMs >= 100)
        {
            lastIdleMs = now;
            char buf[128];
            snprintf(buf, sizeof(buf),
                     "B1=%.3f B2=%.3f B3=%.3f F=%d T=%lus L=%.1fmm R=%.1fdeg",
                     filter1.getFilteredValue(),
                     filter2.getFilteredValue(),
                     filter3.getFilteredValue(),
                     noiseEnabled ? 1 : 0,
                     runtimeSec, screwMm, rotaryDeg);
            Serial.println(buf);
            wifiServer.send(buf);
        }
    }

    // ── 按键 ──
    noiseButton.update();
    if (noiseButton.wasPressed())
    {
        noiseEnabled = !noiseEnabled;
        filter1.setEnabled(noiseEnabled);
        filter2.setEnabled(noiseEnabled);
        filter3.setEnabled(noiseEnabled);
    }

    // ── TCP 命令 ──
    String cmd = wifiServer.readCommand();
    if (cmd.length() > 0)
    {
        scanner.processCommand(cmd);
    }

    // ── 串口命令 ──
    while (Serial.available())
    {
        String line = Serial.readStringUntil('\n');
        line.trim();
        if (line.length() > 0)
            scanner.processCommand(line);
    }
}
