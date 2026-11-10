// OLED 初始化与两套界面的绘制实现：主界面显示运行时间/B/BX/滤波状态，扫描界面显示进度与坐标。
// 调用方传 NAN 表示该通道读数无效：主界面对 B 与 BX 都按 "--" 显示，扫描界面只判 BX。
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
    _oled->println(F("TMR Magnetometer"));
    _oled->println(F("Initializing..."));
    _oled->display();
    // 启动画面保持显示直到 loop() 首次刷新主界面
}

void Display::update(unsigned long runtimeSec, float fieldB, float fieldBx, bool noiseEnabled, uint8_t windowSize)
{
    if (!_oled) return;

    _oled->clearDisplay();
    _oled->setTextSize(1);
    _oled->setTextColor(SSD1306_WHITE);

    char timeStr[20];
    _formatRuntime(runtimeSec, timeStr, sizeof(timeStr));
    _oled->setCursor(0, 0);
    _oled->print(F("Runtime: "));
    _oled->println(timeStr);

    _oled->drawFastHLine(0, 10, SCREEN_WIDTH, SSD1306_WHITE);

    _oled->setTextSize(2);
    _oled->setCursor(0, 18);
    if (isnan(fieldB))
    {
        _oled->print(F("--"));  // 读数无效(如饱和/掉线)如实显示,不显示冻结的旧值
    }
    else
    {
        if (fieldB >= 0) _oled->print(F(" "));
        _oled->print(fieldB, 2);
    }
    _oled->setTextSize(1);
    _oled->setCursor(82, 24);
    _oled->print(F(" Gs"));

    // 新通道(BX):放在 y34-41 空白带一行小字,其余行不动
    _oled->setCursor(0, 34);
    _oled->print(F("BX "));
    if (isnan(fieldBx))
    {
        _oled->print(F("--"));
    }
    else
    {
        if (fieldBx >= 0) _oled->print(F(" "));
        _oled->print(fieldBx, 2);
    }
    _oled->print(F(" Gs"));

    _oled->setTextSize(1);
    _oled->setCursor(0, 42);
    _oled->print(F("Filter: "));
    if (noiseEnabled)
    {
        _oled->print(F("ON("));
        _oled->print(windowSize);
        _oled->print(F(")"));
    }
    else
    {
        _oled->print(F("OFF"));
    }

    _oled->drawFastHLine(0, 54, SCREEN_WIDTH, SSD1306_WHITE);
    _oled->setCursor(0, 56);
    _oled->print(F("UART S:"));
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

void Display::updateScan(float progress, float x, float y, float fieldB, float fieldBx)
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

    // 新通道(BX):放在 y24-31 空白带一行小字,进度条/大字行不动
    _oled->setCursor(0, 24);
    _oled->print(F("BX "));
    if (isnan(fieldBx))
    {
        _oled->print(F("--"));
    }
    else
    {
        if (fieldBx >= 0) _oled->print(F(" "));
        _oled->print(fieldBx, 2);
    }
    _oled->print(F(" Gs"));

    _oled->setTextSize(2);
    _oled->setCursor(0, 32);
    if (fieldB >= 0) _oled->print(F(" "));
    _oled->print(fieldB, 2);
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
