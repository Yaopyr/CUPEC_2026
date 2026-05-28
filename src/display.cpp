#include "display.h"
#include <Wire.h>

Display display;

void Display::begin()
{
    _oled = new Adafruit_SSD1306(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, OLED_RESET);

    // OLED使用独立的I2C总线：GPIO14=SDA, GPIO13=SCL
    Wire.begin(I2C_OLED_SDA, I2C_OLED_SCL, 400000);

    if (!_oled->begin(SSD1306_SWITCHCAPVCC, 0x3C))
    {
        return;
    }

    _oled->clearDisplay();
    _oled->setTextSize(1);
    _oled->setTextColor(SSD1306_WHITE);
    _oled->setCursor(0, 0);
    _oled->println(F("CUPEC 2026"));
    _oled->println(F("TMR Magnetometer"));
    _oled->println(F("Initializing..."));
    _oled->display();
    delay(1000);
    _oled->clearDisplay();
}

void Display::update(unsigned long runtimeSec, float fieldValue, bool noiseEnabled)
{
    if (!_oled) return;

    _oled->clearDisplay();
    _oled->setTextSize(1);
    _oled->setTextColor(SSD1306_WHITE);

    // 第一行：系统开机运行时间
    char timeStr[20];
    _formatRuntime(runtimeSec, timeStr, sizeof(timeStr));
    _oled->setCursor(0, 0);
    _oled->print(F("Runtime: "));
    _oled->println(timeStr);

    // 分隔线
    _oled->drawFastHLine(0, 10, SCREEN_WIDTH, SSD1306_WHITE);

    // 传感器测量值（大字显示）
    _oled->setTextSize(2);
    _oled->setCursor(0, 18);
    if (fieldValue >= 0) _oled->print(F(" "));
    _oled->print(fieldValue, 2);
    _oled->setTextSize(1);
    _oled->setCursor(82, 24);
    _oled->print(F(" Gs"));

    // 降噪状态指示
    _oled->setTextSize(1);
    _oled->setCursor(0, 42);
    _oled->print(F("Filter: "));
    if (noiseEnabled)
    {
        _oled->print(F("ON "));
    }
    else
    {
        _oled->print(F("OFF"));
    }

    // 底部状态栏
    _oled->drawFastHLine(0, 54, SCREEN_WIDTH, SSD1306_WHITE);
    _oled->setCursor(0, 56);
    _oled->print(F("BLE+UART  S:"));
    _oled->print(FILTER_SAMPLE_INTERVAL_MS);
    _oled->print(F("ms"));

    _oled->display();
}

void Display::_formatRuntime(unsigned long totalSec, char* buffer, size_t bufSize)
{
    unsigned long hours = totalSec / 3600;
    unsigned long minutes = (totalSec % 3600) / 60;
    unsigned long seconds = totalSec % 60;
    snprintf(buffer, bufSize, "%02lu:%02lu:%02lu", hours, minutes, seconds);
}

void Display::updateScan(float progress, float x, float y, float field)
{
    if (!_oled) return;

    _oled->clearDisplay();
    _oled->setTextSize(1);
    _oled->setTextColor(SSD1306_WHITE);

    _oled->setCursor(0, 0);
    _oled->print(F("SCANNING "));
    int pct = (int)(progress * 100);
    _oled->print(pct);
    _oled->print(F("%"));

    _oled->drawFastHLine(0, 10, SCREEN_WIDTH, SSD1306_WHITE);

    _oled->setCursor(0, 16);
    _oled->print(F("X="));
    _oled->print(x, 1);
    _oled->print(F(" Y="));
    _oled->print(y, 1);

    _oled->setTextSize(2);
    _oled->setCursor(0, 32);
    if (field >= 0) _oled->print(F(" "));
    _oled->print(field, 2);
    _oled->setTextSize(1);
    _oled->setCursor(82, 38);
    _oled->print(F(" Gs"));

    int barWidth = (int)(progress * SCREEN_WIDTH);
    _oled->drawRect(0, 54, SCREEN_WIDTH, 10, SSD1306_WHITE);
    if (barWidth > 0)
    {
        _oled->fillRect(0, 54, barWidth, 10, SSD1306_WHITE);
    }

    _oled->display();
}
