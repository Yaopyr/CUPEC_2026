#include "display.h"
#include <Wire.h>

Display display;

void Display::begin()
{
    if (_oled) return;  // 防止重复初始化泄漏内存
    _oled = new Adafruit_SSD1306(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, OLED_RESET);

    // OLED使用独立I2C总线：GPIO14=SDA, GPIO13=SCL
    Wire.begin(I2C_OLED_SDA, I2C_OLED_SCL, 400000);

    if (!_oled->begin(SSD1306_SWITCHCAPVCC, OLED_ADDR))
    {
        delete _oled;
        _oled = nullptr;
        return;
    }

    _oled->clearDisplay();
    _oled->setTextSize(1);
    _oled->setTextColor(SSD1306_WHITE);
    _oled->setCursor(0, 0);
    _oled->println(F("CUPEC 2026"));
    _oled->println(F("3CH TMR Scanner"));
    _oled->println(F("Initializing..."));
    _oled->display();
}

void Display::update(unsigned long runtimeSec, float b1, float b2, float b3,
                     bool filterOn, float screwMm, float rotaryDeg)
{
    if (!_oled) return;

    _oled->clearDisplay();
    _oled->setTextSize(1);
    _oled->setTextColor(SSD1306_WHITE);

    // Line 0: Runtime
    char timeStr[20];
    _formatRuntime(runtimeSec, timeStr, sizeof(timeStr));
    _oled->setCursor(0, 0);
    _oled->print(F("T:"));
    _oled->print(timeStr);

    // Filter status
    _oled->setCursor(72, 0);
    _oled->print(filterOn ? F("F:ON") : F("F:OFF"));

    // Positions
    _oled->setCursor(0, 10);
    _oled->print(F("L:"));
    _oled->print(screwMm, 1);
    _oled->print(F("mm R:"));
    _oled->print(rotaryDeg, 1);
    _oled->print(F("d"));

    _oled->drawFastHLine(0, 21, SCREEN_WIDTH, SSD1306_WHITE);

    // 3-channel field values
    _oled->setCursor(0, 25);
    _oled->print(F("B1:"));
    _oled->print(b1, 2);

    _oled->setCursor(0, 37);
    _oled->print(F("B2:"));
    _oled->print(b2, 2);

    _oled->setCursor(0, 49);
    _oled->print(F("B3:"));
    _oled->print(b3, 2);

    _oled->setCursor(0, 56);
    _oled->print(F("S:"));
    _oled->print(FILTER_SAMPLE_INTERVAL_MS);
    _oled->print(F("ms"));

    _oled->display();
}

void Display::updateScan(float progress, float screwMm, float rotaryDeg,
                         float b1, float b2, float b3)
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

    _oled->setCursor(0, 10);
    _oled->print(F("L:"));
    _oled->print(screwMm, 1);
    _oled->print(F("mm R:"));
    _oled->print(rotaryDeg, 1);
    _oled->print(F("d"));

    _oled->drawFastHLine(0, 21, SCREEN_WIDTH, SSD1306_WHITE);

    // 3-channel field values (compact)
    _oled->setCursor(0, 25);
    _oled->print(F("B1="));
    _oled->print(b1, 2);

    _oled->setCursor(64, 25);
    _oled->print(F("B2="));
    _oled->print(b2, 2);

    _oled->setCursor(0, 37);
    _oled->print(F("B3="));
    _oled->print(b3, 2);

    // Progress bar at bottom
    int barWidth = (int)(progress * SCREEN_WIDTH);
    if (barWidth > SCREEN_WIDTH) barWidth = SCREEN_WIDTH;  // L: 钳位防止越界
    _oled->drawRect(0, 54, SCREEN_WIDTH, 10, SSD1306_WHITE);
    if (barWidth > 0)
    {
        _oled->fillRect(0, 54, barWidth, 10, SSD1306_WHITE);
    }

    _oled->display();
}

void Display::_formatRuntime(unsigned long totalSec, char* buffer, size_t bufSize)
{
    unsigned long hours = totalSec / 3600;
    unsigned long minutes = (totalSec % 3600) / 60;
    unsigned long seconds = totalSec % 60;
    snprintf(buffer, bufSize, "%02lu:%02lu:%02lu", hours, minutes, seconds);
}
