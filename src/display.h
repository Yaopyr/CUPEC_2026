// OLED(SSD1306 128x64, I2C Wire) 显示封装：空闲主界面与扫描界面两套布局。
#ifndef DISPLAY_H
#define DISPLAY_H

#include "config.h"
#include <Adafruit_SSD1306.h>

#define OLED_RESET    -1

class Display
{
public:
    void begin();
    void update(unsigned long runtimeSec, float fieldB, float fieldBx, bool noiseEnabled, uint8_t windowSize);
    void updateScan(float progress, float x, float y, float fieldB, float fieldBx);

private:
    Adafruit_SSD1306 *_oled;
    void _formatRuntime(unsigned long totalSec, char* buffer, size_t bufSize);
};

extern Display display;

#endif
