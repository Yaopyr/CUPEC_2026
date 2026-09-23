// CUPEC 2026 — 高精度磁场测量系统主程序
//
// 单线程协作式调度器（无 RTOS），loop() 以 ~10kHz 帧率轮询所有子系统：
//   按钮 → 串口/WiFi 命令 → 传感器采样(2ms) → 电机更新(每帧) → 扫描数据出队 → 显示(200ms)
//
// 扫描期间 vs 非扫描期间有不同的控制路径：
//   扫描：scanner.update() 驱动状态机 + 电机，主循环仅消费输出缓冲并刷新显示
//   非扫描：主循环驱动电机更新 + 传感器采样 + 数据发送
//
// 输出通道：USB CDC (Serial) + UART0 COM口 (Serial0, GPIO43/44) + WiFi TCP
// 扫描数据通过环形缓冲区（256条）解耦采样与发送

#include <Arduino.h>
#include "config.h"
#include "sensor.h"
#include "filter.h"
#include "display.h"
#include "button.h"
#include "stepper.h"
#include "scanner.h"
#include "wifi_server.h"

static Stepper motorX(MOTOR_ADDR_X, 'X');
static Stepper motorY(MOTOR_ADDR_Y, 'Y');
static Stepper motorZ(MOTOR_ADDR_Z, 'Z');
static Scanner scanner;

static bool           noiseEnabled = true;
static float          filteredField = 0.0f;   // 经滤波器处理的值（空闲显示/发送用）
static float          rawFieldLatest = 0.0f;  // 传感器原始值（扫描时注入，保留缺陷信号）
static unsigned long  systemStartTime = 0;
static unsigned long  lastSampleTime = 0;
static unsigned long  lastSensorCheckMs = 0;
static unsigned long  lastDisplayTime = 0;
static unsigned long  lastTransmitTime = 0;
static unsigned long  lastSensorErrorTime = 0;
static unsigned long  lastReconnectTime = 0;
static unsigned long  lastMotorRecheckMs = 0;
static uint8_t        motorRecheckIdx = 0;
static String         serialCmdBuf;
static String         serial0CmdBuf;

static void transmitData(float fieldValue, bool filterStatus, unsigned long runtime)
{
    char dataStr[64];
    if (isnan(fieldValue))
        snprintf(dataStr, sizeof(dataStr), "B=ERRGs F=%d W=%d T=%lus",
                 filterStatus ? 1 : 0, filter.getWindowSize(), runtime);
    else
        snprintf(dataStr, sizeof(dataStr), "B=%.3fGs F=%d W=%d T=%lus",
                 fieldValue, filterStatus ? 1 : 0, filter.getWindowSize(), runtime);
    Serial.println(dataStr);
    Serial0.println(dataStr);
    wifiServer.send(dataStr);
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
    delay(500);  // USB CDC 枚举等待

    // 先初始化 OLED 显示启动画面；WiFi 连接可能耗时 10+ 秒
    display.begin();

    wifiServer.begin(WIFI_STA_SSID, WIFI_STA_PASSWORD, WIFI_TCP_PORT);

    sensor.begin();
    if (!sensor.isConnected())
    {
        // 不在此死等:loop() 中已有 I2C 健康探测 + 后台重连 + NAN 保护,
        // 传感器接触不良时系统其余部分(电机/WiFi/OLED)仍正常可用
        Serial.println(F("ERROR: ADS1115 not found! Check I2C wiring (GPIO9=SDA, GPIO10=SCL)."));
        Serial0.println(F("ERROR: ADS1115 not found! Check I2C wiring (GPIO9=SDA, GPIO10=SCL)."));
        Serial.println(F("Will retry in background — continuing boot"));
        Serial0.println(F("Will retry in background — continuing boot"));
    }

    filter.begin();
    filter.setEnabled(true);
    noiseEnabled = true;

    noiseButton.begin();

    Stepper::beginBus();  // 共用 UART1 总线,必须在各电机 begin() 前初始化(RX 电平 + 回环自检)

    // 驱动器上电需要约 2s 才接受串口命令(官方例程与 test1 都留了这个延时)。
    // 不留的话首轮在线检测必然全部超时,三轴会被判成离线,之后所有运动命令被静默跳过
    delay(MOTOR_BOOT_DELAY_MS);

    motorX.begin();
    motorX.invertDirection(MOTOR_X_INVERTED);
    motorY.begin();
    motorY.invertDirection(MOTOR_Y_INVERTED);
    motorZ.begin();
    motorZ.invertDirection(MOTOR_Z_INVERTED);  // 必须在 enable() 前:enable 会按 _dirSign 换算位置
    motorZ.enable();  // Z 轴开机即锁定，全程保持使能防止重力下坠

    // 广播探测(00 15 6B,与地址无关):有应答但地址不符 → 地址设错;
    // 完全无应答 → 片外接线/电平问题,与固件无关
    Stepper::probeBus();

#if MOTOR_SELFTEST
    // 逐轴打印原始 hex 应答 + 0x3A 状态位译码 + 相电流:
    // "总线通、命令发了、电机不转"的原因(未使能/堵转保护/限位触发)都在这几行里
    motorX.selfTest();
    motorY.selfTest();
    motorZ.selfTest();
#endif

    scanner.begin(&motorX, &motorY, &motorZ);
    scanner.setSpeed(MOTOR_DEFAULT_SPEED_MMPS);
    scanner.setWifiReconfigureCb([](const char* ssid, const char* pass, uint16_t port) {
        wifiServer.reconfigure(ssid, pass, port);
    });

    systemStartTime = millis();

    Serial.println(F("CUPEC 2026 TMR Magnetometer Ready"));
    Serial0.println(F("CUPEC 2026 TMR Magnetometer Ready"));
    Serial.println(F("Commands: scan_point, scan_line, home, move, stop, config, defect, wifi"));
    Serial0.println(F("Commands: scan_point, scan_line, home, move, stop, config, defect, wifi"));
}

void loop()
{
    wifiServer.update();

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
        else if (serialCmdBuf.length() < 512)
        {
            serialCmdBuf += c;
        }
        else
        {
            // 超长命令：丢弃整行，重置缓冲区防止卡住后续命令
            serialCmdBuf = "";
            while (Serial.available() > 0) {
                char skip = Serial.read();
                if (skip == '\n' || skip == '\r') break;
            }
        }
    }

    // 串口命令 (UART0 COM口)
    while (Serial0.available() > 0)
    {
        char c = Serial0.read();
        if (c == '\n' || c == '\r')
        {
            if (serial0CmdBuf.length() > 0)
            {
                processIncomingCommand(serial0CmdBuf);
                serial0CmdBuf = "";
            }
        }
        else if (serial0CmdBuf.length() < 512)
        {
            serial0CmdBuf += c;
        }
        else
        {
            // 超长命令：丢弃整行，重置缓冲区防止卡住后续命令
            serial0CmdBuf = "";
            while (Serial0.available() > 0) {
                char skip = Serial0.read();
                if (skip == '\n' || skip == '\r') break;
            }
        }
    }

    // WiFi 命令
    String wifiCmd = wifiServer.readCommand();
    processIncomingCommand(wifiCmd);

    // 传感器 I2C 健康探测（每秒一次），断连时自动触发重连
    unsigned long now = millis();
    if (now - lastSensorCheckMs >= 1000)
    {
        lastSensorCheckMs = now;
        sensor.checkConnection();
        if (!sensor.isConnected())
        {
            sensor.begin();  // begin() 内部有 5s 重试节流
        }
    }

    // 电机离线自愈:每 MOTOR_RECHECK_MS 重探测一个离线轴(轮转)。
    // 没有它,首轮在线检测失败会让该轴永久离线,必须断电重启才能恢复
    if (now - lastMotorRecheckMs >= MOTOR_RECHECK_MS)
    {
        lastMotorRecheckMs = now;
        for (int i = 0; i < 3; i++)
        {
            uint8_t k = (uint8_t)((motorRecheckIdx + i) % 3);
            Stepper* s = (k == 0) ? &motorX : (k == 1) ? &motorY : &motorZ;
            if (!s->isOnline())
            {
                s->recheck();
                motorRecheckIdx = (uint8_t)((k + 1) % 3);
                break;  // 每次只探测一个轴:离线时单次探测要 200ms+,避免连续阻塞主循环
            }
        }
    }

    // 传感器采集（含故障检测，NAN值不输入滤波器避免污染窗口）
    if (now - lastSampleTime >= FILTER_SAMPLE_INTERVAL_MS)
    {
        lastSampleTime = now;
        float rawField = sensor.readMagneticField();
        if (isnan(rawField))
        {
            // 传感器异常：保持上次有效值，不更新滤波器
            if (now - lastSensorErrorTime > 1000)
            {
                Serial.println(F("WARNING: Sensor read failed — keeping last valid value"));
                Serial0.println(F("WARNING: Sensor read failed — keeping last valid value"));
                lastSensorErrorTime = now;
            }
            // 每 30s 尝试重连
            if (!sensor.isConnected() && now - lastReconnectTime > 30000)
            {
                sensor.begin();
                lastReconnectTime = now;
            }
        }
        else
        {
            filteredField = filter.update(rawField);
            rawFieldLatest = rawField;  // 保留原始值供扫描使用
        }
    }

    // 电机更新（扫描期间由 Scanner::update() 内部驱动，避免双重更新）
    if (!scanner.isScanning())
    {
        motorX.update();
        motorY.update();
        motorZ.update();
    }

    // 扫描数据发送（环形缓冲区 → Serial + Serial0 + WiFi）
    // 每轮 loop 限量发 MAX_TX_PER_LOOP 条,不要一次把整个环形缓冲泼出去:
    // Serial0(硬件 UART @115200)一条约 3.4ms,256 条就是近 1 秒不服务 USB CDC ——
    // 而 USB CDC 的写是阻塞的,主机侧若是无限期的阻塞写就会和这里互相等成死锁
    // (固件卡在 TX、不读 RX;主机卡在写、不读 RX)。摊到多轮里发,主循环保持响应。
    // 环形缓冲满了由 scanner 记溢出,状态机不受影响。
    for (int i = 0; i < MAX_TX_PER_LOOP && scanner.hasOutputData(); i++)
    {
        String data = scanner.popOutputData();
        Serial.println(data);
        Serial0.println(data);
        wifiServer.send(data.c_str());
    }

    // 扫描模式：注入原始传感器值（保留缺陷信号锐度），不经过滤波器
    // 空闲显示和串口发送使用 filteredField（稳定读数）
    if (scanner.isScanning())
    {
        if (!isnan(rawFieldLatest)) scanner.setFieldValue(rawFieldLatest);
        scanner.update();

        if (now - lastDisplayTime >= DISPLAY_REFRESH_MS)
        {
            lastDisplayTime = now;
            display.updateScan(scanner.getProgress(),
                             scanner.getCurrentX(),
                             scanner.getCurrentY(),
                             filteredField);  // OLED显示滤波值，读数稳定
        }
    }
    else
    {
        // 普通模式
        unsigned long runtimeSec = (now - systemStartTime) / 1000;

        if (now - lastTransmitTime >= DATA_SEND_INTERVAL_MS)
        {
            lastTransmitTime = now;
            transmitData(filteredField, noiseEnabled, runtimeSec);
        }

        if (now - lastDisplayTime >= DISPLAY_REFRESH_MS)
        {
            lastDisplayTime = now;
            display.update(runtimeSec, filteredField, noiseEnabled, filter.getWindowSize());
        }
    }
}
