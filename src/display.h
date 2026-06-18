#ifndef DISPLAY_H
#define DISPLAY_H

#include "config.h"
#include <Adafruit_SSD1306.h>

#define OLED_RESET    -1

class Display
{
public:
    Display() : _oled(nullptr) {}
    void begin();
    void update(unsigned long runtimeSec, float b1, float b2, float b3,
                bool filterOn, float screwMm, float rotaryDeg);
    void updateScan(float progress, float screwMm, float rotaryDeg,
                    float b1, float b2, float b3);

private:
    Adafruit_SSD1306 *_oled;
    void _formatRuntime(unsigned long totalSec, char* buffer, size_t bufSize);
};

extern Display display;

#endif
