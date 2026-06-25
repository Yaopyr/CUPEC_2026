/**
 * 管道磁损伤检测系统 - ESP32-S3 主控固件
 * 
 * 三叶风扇状 TMR2652 探头 管道内部 MFL 探伤
 * 
 * 接线参考 (基于主控PCB网表):
 *   USB (UART0)          -> 上位机 Python
 *   UART1 (HMI屏 TX/RX)  -> GPIO7(TX) / GPIO8(RX) 接淘晶驰 X570
 *   I2C (GPIO9=SDA, GPIO10=SCL) -> 2x ADS1115 16位外部ADC
 *     U1(addr=0x48, ADDR=GND):
 *       AIN0-AIN1 -> H1(探头A VOUT/VREF)
 *       AIN2-AIN3 -> H2(探头B VOUT/VREF)
 *     U2(addr=0x49, ADDR=VCC):
 *       AIN0-AIN1 -> H3(探头C VOUT/VREF)
 *   传感器连接器 H1/H2/H3 (4P, 2.54mm):
 *     Pin1=VOUT  Pin2=VCC(3.3V)  Pin3=VREF  Pin4=GND
 *   Z轴步进电机:
 *     GPIO16=STEP  GPIO17=DIR  GPIO18=ENABLE
 *     GPIO38=MIN限位(归零)  GPIO39=MAX限位(行程)
 */

#include <Arduino.h>
#include <ArduinoJson.h>
#include <Adafruit_ADS1X15.h>

// ============================================================
// 调试开关
// ============================================================
#define HMI_DEBUG_ECHO      1   // 1=所有发往HMI的指令回显到USB串口
#define HMI_DEBUG_RAW       1   // 1=每2秒打印原始ADC和磁场值
#define MOTOR_ENABLED       0   // 0=无电机调试模式(不产生步进脉冲)  1=接电机后启用

// ============================================================
// HMI 屏通信
// ============================================================
#define HMI_BAUDRATE        115200

// ============================================================
// TMR2652 传感器校准参数 (3.3V供电)
// TMR265x 灵敏度: 7~15 mV/V/G (ratiometric), 3.3V时约23~50 mV/G
// 需根据实际传感器型号校准
// ============================================================
#define SENS_ZERO_MV        1650.0f   // 零磁场差分电压 (mV), 即 VCC/2
#define TMR_SENSITIVITY     45.0f     // 灵敏度 mV/Gs (TMR2652: ~23-50, 需实测校准)

// ============================================================
// 系统参数
// ============================================================
#define ALARM_THRESHOLD_MT  57.0f     // 报警阈值 mT (低于此值触发警报)
#define Z_STEPS_PER_MM      80        // Z 轴每毫米步数
#define WAVE_BUF_SIZE       256       // 波形缓冲区深度
#define SAMPLE_INTERVAL_MS  50        // 采样间隔 ms
#define DAMAGE_MAX_COUNT    7         // 最大损伤记录数

// ============================================================
// 引脚定义
// ============================================================

// --- HMI 屏 (UART1) ---
#define HMI_TX_PIN          7
#define HMI_RX_PIN          8

// --- I2C (ADS1115) ---
#define I2C_SDA_PIN         9
#define I2C_SCL_PIN         10
#define ADS1115_ADDR_U1     0x48    // ADDR→GND, 读探头A/B
#define ADS1115_ADDR_U2     0x49    // ADDR→VCC, 读探头C

// --- Z 轴步进电机 ---
#define Z_STEP_PIN          16
#define Z_DIR_PIN           17
#define Z_ENABLE_PIN        18
#define Z_MIN_LIMIT_PIN     38   // 归零限位 (常开, 触发=HIGH)
#define Z_MAX_LIMIT_PIN     39   // 行程限位 (常开, 触发=HIGH)

// ============================================================
// HMI 控件 ID
// ============================================================

// Number 控件 — 磁场 (mT*10), 实际ID与HMI项目一致
#define HMI_N0              12  // 探头A 磁场
#define HMI_N1              13  // 探头B 磁场
#define HMI_N2              14  // 探头C 磁场

// Number 控件 — 系统信息
#define HMI_N3              3   // 采集点数
#define HMI_N4              4   // 录制时长(秒)
#define HMI_N5              5   // 轴向位置(mm*10)

// Text 控件
#define HMI_T1              1   // 状态文字 "正在记录"/"未记录"
#define HMI_T2              2   // 警报文字 "警报，检测到异常数值"/""

// 波形控件 (s) — 实际ID与HMI项目一致
// s1: 探头A(ID=6)  s2: 探头B(ID=7)  s3: 探头C(ID=8)
#define HMI_S1              6
#define HMI_S2              7
#define HMI_S3              8

// 损伤记录 Number 控件起始 ID (7行×4列)
// 索引: n6~n12  角度: n13~n19  宽度: n20~n26  轴向: n27~n33
#define HMI_DMG_INDEX_BASE  6
#define HMI_DMG_ANGLE_BASE  13
#define HMI_DMG_WIDTH_BASE  20
#define HMI_DMG_AXIAL_BASE  27

// 探头角度 (极坐标, 以正上方为0°, 顺时针)
#define PROBE_A_ANGLE_DEG   0.0f
#define PROBE_B_ANGLE_DEG   120.0f
#define PROBE_C_ANGLE_DEG   240.0f

// ============================================================
// 全局状态
// ============================================================

// 两个 ADS1115 芯片, 共享 I2C 总线
Adafruit_ADS1115 ads1;  // U1, addr=0x48, 探头A+B
Adafruit_ADS1115 ads2;  // U2, addr=0x49, 探头C

struct SystemState {
    // 磁场数据 (mT)
    float probe_mT[3];

    // 原始ADC值 (ADS1115 16-bit 差分, 调试用)
    int16_t raw_vout[3];

    // Z 轴
    float z_position_mm;
    bool z_homing;
    bool z_homed;

    // 记录状态
    bool recording;
    bool recording_paused;       // b4 暂停中 (不清除波形)
    unsigned long recording_start_ms;
    unsigned long frozen_elapsed_sec;
    unsigned long paused_elapsed_sec;  // 暂停时锁定的时长
    unsigned long sample_count;

    // 电机参数 (来自 scan_line 命令)
    float scan_area_x_mm;
    float scan_area_y_mm;
    float scan_resolution_mm;
    unsigned long scan_speed;
    float scan_target_z_mm;

    // 损伤
    uint8_t damage_count;
    bool damage_dirty;           // 损伤记录有变更时置true, 避免每帧推送28条指令
} sys_state;

// 损伤记录
struct DamageRecord {
    uint16_t index;
    uint16_t angle_x10;   // 角度 * 10
    uint16_t width_x10;   // 宽度 mm * 10
    uint16_t axial_x10;   // 轴向位置 mm * 10
    bool active;
};
DamageRecord damage_records[DAMAGE_MAX_COUNT];

// 波形缓冲区 (环形, 3 通道)
int16_t wave_buffer[3][WAVE_BUF_SIZE];
uint16_t wave_head;          // 写入指针 (环形, 0..WAVE_BUF_SIZE-1)

// 损伤检测状态机
struct DamageDetectState {
    bool in_damage;
    float entry_z_mm;
    unsigned long damage_width_samples;
} dmg_detect;

// HMI 接收缓冲
String hmi_rx_buffer;
unsigned long hmi_last_byte_ms;

// 步进脉冲计时
unsigned long last_step_us;
bool z_moving;

// ============================================================
// 前向声明
// ============================================================
void init_hardware();
void read_all_probes();
void send_hmi_command(const char *format, ...);
void send_data_to_hmi();
void process_json_command(const char *json_str);
void cmd_home();
void cmd_scan_line(float x_mm, float y_mm, float res_mm, unsigned long speed);
void cmd_stop();
void cmd_export();
void start_recording();
void stop_recording();
void update_damage_detection();
void record_damage_entry(uint8_t probe_idx);
void clear_damage_records();
void push_damage_to_hmi();
void reset_wave_display();
void step_motor_loop();

// ============================================================
// 硬件初始化
// ============================================================
void init_hardware() {
    Serial.println("[INIT] Configuring hardware...");

    // -- HMI 屏 UART --
    Serial1.begin(HMI_BAUDRATE, SERIAL_8N1, HMI_RX_PIN, HMI_TX_PIN);
    Serial.println("[INIT] UART1 (HMI) ready @ 115200 bps");

    // -- I2C + ADS1115 --
    Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
    Wire.setClock(400000);  // 400kHz Fast I2C

    bool ok1 = ads1.begin(ADS1115_ADDR_U1, &Wire);
    bool ok2 = ads2.begin(ADS1115_ADDR_U2, &Wire);
    if (ok1 && ok2) {
        Serial.println("[INIT] ADS1115 x2 detected OK");
    } else {
        Serial.printf("[INIT] ADS1115 detect: U1=%d U2=%d\n", ok1, ok2);
    }

    // 增益: GAIN_ONE = ±4.096V, 适合 TMR2652 输出范围
    ads1.setGain(GAIN_ONE);
    ads2.setGain(GAIN_ONE);
    // 数据率: 860 SPS 最高速
    ads1.setDataRate(RATE_ADS1115_860SPS);
    ads2.setDataRate(RATE_ADS1115_860SPS);

    Serial.println("[INIT] ADS1115 configured (GAIN_ONE, 860SPS)");

    // -- 电机 --
#if MOTOR_ENABLED
    pinMode(Z_STEP_PIN, OUTPUT);
    pinMode(Z_DIR_PIN, OUTPUT);
    pinMode(Z_ENABLE_PIN, OUTPUT);
    digitalWrite(Z_STEP_PIN, LOW);
    digitalWrite(Z_DIR_PIN, LOW);
    digitalWrite(Z_ENABLE_PIN, HIGH);      // 默认禁用
    pinMode(Z_MIN_LIMIT_PIN, INPUT_PULLDOWN);
    pinMode(Z_MAX_LIMIT_PIN, INPUT_PULLDOWN);
    Serial.println("[INIT] Motor pins configured");
#else
    Serial.println("[INIT] Motor DISABLED (MOTOR_ENABLED=0)");
#endif

    // -- 状态初始化 --
    sys_state.z_position_mm = 0;
    sys_state.z_homing = false;
    sys_state.z_homed = false;
    sys_state.recording = false;
    sys_state.sample_count = 0;
    sys_state.frozen_elapsed_sec = 0;
    sys_state.scan_area_x_mm = 10;
    sys_state.scan_area_y_mm = 10;
    sys_state.scan_resolution_mm = 1;
    sys_state.scan_speed = 2000;
    sys_state.damage_count = 0;
    sys_state.damage_dirty = false;

    wave_head = 0;
    memset(wave_buffer, 0, sizeof(wave_buffer));
    memset(damage_records, 0, sizeof(damage_records));

    dmg_detect.in_damage = false;
    dmg_detect.entry_z_mm = 0;
    dmg_detect.damage_width_samples = 0;

    hmi_rx_buffer = "";
    hmi_last_byte_ms = 0;

    z_moving = false;
    last_step_us = 0;

    // HMI 初始显示
    Serial.println("[INIT] Sending initial display values...");
    send_hmi_command("t%d.txt=\"\\xCE\\xB4\\xBC\\xC7\\xC2\\xBC\"", HMI_T1);  // 未记录
    send_hmi_command("t%d.txt=\"\"", HMI_T2);
    send_hmi_command("n%d.val=0", HMI_N5);
    send_hmi_command("n%d.val=0", HMI_N0);
    send_hmi_command("n%d.val=0", HMI_N1);
    send_hmi_command("n%d.val=0", HMI_N2);
    send_hmi_command("n%d.val=0", HMI_N3);
    send_hmi_command("n%d.val=0", HMI_N4);
    clear_damage_records();
    reset_wave_display();

    Serial.println("[INIT] Hardware init complete.");
}

// ============================================================
// ADC 差分电压读取 (TMR2652: VOUT - VREF)
// ADS1115 差分电压读取 (16-bit ADC via I2C)
// GAIN_ONE: ±4.096V, 1 LSB = 0.125mV
// ============================================================
float adc_to_voltage(int16_t raw) {
    // GAIN_ONE: ±4.096V, 1 LSB = 0.125 mV
    return raw * 0.000125f;
}

// ============================================================
// 读取全部探头磁场 (ADS1115 差分 → Gauss → mT)
// ============================================================
void read_all_probes() {
    int16_t raw;
    float diffV, fieldGs;

    // 探头 A (U1: AIN0-AIN1)
    raw = ads1.readADC_Differential_0_1();
    diffV = adc_to_voltage(raw);
    sys_state.raw_vout[0] = raw;
    fieldGs = (diffV * 1000.0f) / TMR_SENSITIVITY;
    sys_state.probe_mT[0] = fieldGs * 0.1f;

    // 探头 B (U1: AIN2-AIN3)
    raw = ads1.readADC_Differential_2_3();
    diffV = adc_to_voltage(raw);
    sys_state.raw_vout[1] = raw;
    fieldGs = (diffV * 1000.0f) / TMR_SENSITIVITY;
    sys_state.probe_mT[1] = fieldGs * 0.1f;

    // 探头 C (U2: AIN0-AIN1)
    raw = ads2.readADC_Differential_0_1();
    diffV = adc_to_voltage(raw);
    sys_state.raw_vout[2] = raw;
    fieldGs = (diffV * 1000.0f) / TMR_SENSITIVITY;
    sys_state.probe_mT[2] = fieldGs * 0.1f;
}

// ============================================================
// 发送 HMI 指令 (原生指令, 尾部 \\xFF\\xFF\\xFF)
// ============================================================
void send_hmi_command(const char *format, ...) {
    char buf[160];  // 预留3字节给\xFF\xFF\xFF
    va_list args;
    va_start(args, format);
    int len = vsnprintf(buf, sizeof(buf) - 4, format, args);
    va_end(args);

    // 在buffer末尾直接拼接 \xFF\xFF\xFF, 然后用 print() 一次性发送
    // 这与测试中 Serial1.print("n0.val=555\xFF\xFF\xFF") 完全相同
    buf[len]     = '\xFF';
    buf[len + 1] = '\xFF';
    buf[len + 2] = '\xFF';
    buf[len + 3] = '\0';

    Serial1.print(buf);       // 一次性发送完整指令(含结束符)
    delay(2);                 // 2ms 等待HMI处理 (115200bps下20字节约1.7ms)

    if (HMI_DEBUG_ECHO) {
        buf[len] = '\0';      // 临时截断用于调试输出
        Serial.print("[HMI] ");
        Serial.println(buf);
    }
}

// ============================================================
// 推送波形数据到 HMI
// ============================================================
void push_wave_to_hmi() {
    int idx = wave_head;  // 当前最新数据点索引
    for (int ch = 0; ch < 3; ch++) {
        int16_t val = wave_buffer[ch][idx];
        // s1/s2/s3 各单通道波形 (ID=7,8,9)
        send_hmi_command("add %d,0,%d", HMI_S1 + ch, val);
    }
}

// ============================================================
// 发送所有数据到 HMI (每帧调用)
// ============================================================
void send_data_to_hmi() {
    unsigned long elapsed;
    if (sys_state.recording && !sys_state.recording_paused) {
        elapsed = (millis() - sys_state.recording_start_ms) / 1000;
    } else if (sys_state.recording && sys_state.recording_paused) {
        // 暂停中: 显示冻结的时长
        elapsed = (sys_state.paused_elapsed_sec - sys_state.recording_start_ms) / 1000;
    } else {
        elapsed = sys_state.frozen_elapsed_sec;
    }

    // 三探头磁场 mT (×100, HMI设2位小数)
    send_hmi_command("n0.val=%d", (int)(sys_state.probe_mT[0] * 100.0f));
    send_hmi_command("n1.val=%d", (int)(sys_state.probe_mT[1] * 100.0f));
    send_hmi_command("n2.val=%d", (int)(sys_state.probe_mT[2] * 100.0f));

    // 采样点数 & 时长
    send_hmi_command("n%d.val=%lu", HMI_N3, sys_state.sample_count);
    send_hmi_command("n%d.val=%lu", HMI_N4, elapsed);

    // Z 轴位置 (mm * 10 = 1位小数)
    send_hmi_command("n%d.val=%ld", HMI_N5, (long)(sys_state.z_position_mm * 10.0f));

    // 损伤记录 (仅变更时推送, 避免每帧28条指令压满HMI缓冲区)
    if (sys_state.damage_dirty) {
        push_damage_to_hmi();
    }
}

// ============================================================
// JSON 命令解析
// ============================================================
void process_json_command(const char *json_str) {
    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, json_str);

    if (err) {
        Serial.print("[CMD] JSON parse error: ");
        Serial.println(err.c_str());
        return;
    }

    const char *cmd = doc["cmd"];
    if (!cmd) return;

    Serial.print("[CMD] Received: ");
    Serial.println(json_str);

    if (strcmp(cmd, "home") == 0) {
        cmd_home();

    } else if (strcmp(cmd, "scan_line") == 0) {
        float x = doc["x"] | 100.0f;
        float y = doc["y"] | 100.0f;
        float res = doc["res"] | 1.0f;
        unsigned long speed = doc["speed"] | 2000;
        cmd_scan_line(x, y, res, speed);

    } else if (strcmp(cmd, "stop") == 0) {
        cmd_stop();

    } else if (strcmp(cmd, "export_csv") == 0 || strcmp(cmd, "export_png") == 0) {
        cmd_export();

    } else if (strcmp(cmd, "move") == 0) {
        // 上位机直接控制电机移动
        float mx = doc["x"] | 0.0f;
        float my = doc["y"] | 0.0f;
        float mz = doc["z"] | 0.0f;
        float mspeed = doc["speed"] | 2000;
        Serial.printf("{\"cmd\":\"move\",\"status\":\"not_implemented\","
                       "\"x\":%.1f,\"y\":%.1f,\"z\":%.1f}\n", mx, my, mz);

    } else if (strcmp(cmd, "config") == 0) {
        Serial.println("{\"cmd\":\"config\",\"status\":\"ok\"}");

    } else if (strcmp(cmd, "pause") == 0) {
        // b4 按钮: 暂停/恢复切换
        if (!sys_state.recording) {
            Serial.println("{\"cmd\":\"pause\",\"status\":\"not_recording\"}");
        } else if (sys_state.recording_paused) {
            // 恢复录制
            sys_state.recording_paused = false;
            sys_state.recording_start_ms += (millis() - sys_state.paused_elapsed_sec);  // 补偿暂停时间，使 elapsed 连续
            send_hmi_command("t%d.txt=\"\\xD5\\xFD\\xD4\\xDA\\xBC\\xC7\\xC2\\xBC\"", HMI_T1);  // 正在记录
            Serial.println("{\"cmd\":\"pause\",\"status\":\"resumed\"}");
        } else {
            // 暂停录制
            sys_state.recording_paused = true;
            sys_state.paused_elapsed_sec = millis();  // 记录暂停时刻
            send_hmi_command("t%d.txt=\"\\xD2\\xD1\\xD4\\xDD\\xCD\\xA3\"", HMI_T1);  // 已暂停
            Serial.println("{\"cmd\":\"pause\",\"status\":\"paused\"}");
        }

    } else {
        Serial.printf("{\"cmd\":\"%s\",\"status\":\"unknown\"}\n", cmd);
    }
}

// ============================================================
// 命令: 归零
// ============================================================
void cmd_home() {
    Serial.println("{\"cmd\":\"home\",\"status\":\"homing\"}");

    // 停止录制
    if (sys_state.recording) {
        stop_recording();
    }

    // Z 轴反向移动到限位开关
#if MOTOR_ENABLED
    digitalWrite(Z_ENABLE_PIN, LOW);   // 使能
    digitalWrite(Z_DIR_PIN, LOW);      // 反向

    unsigned long step_delay_us = 500;
    while (digitalRead(Z_MIN_LIMIT_PIN) == LOW) {
        digitalWrite(Z_STEP_PIN, HIGH);
        delayMicroseconds(step_delay_us);
        digitalWrite(Z_STEP_PIN, LOW);
        delayMicroseconds(step_delay_us);
    }

    digitalWrite(Z_ENABLE_PIN, HIGH);  // 禁用
#endif
    sys_state.z_position_mm = 0;
    sys_state.z_homed = true;
    sys_state.sample_count = 0;
    sys_state.frozen_elapsed_sec = 0;
    wave_head = 0;
    memset(wave_buffer, 0, sizeof(wave_buffer));
    clear_damage_records();
    reset_wave_display();

    // 更新 HMI 状态
    send_hmi_command("t%d.txt=\"\\xCE\\xB4\\xBC\\xC7\\xC2\\xBC\"", HMI_T1);  // 未记录
    send_hmi_command("n%d.val=0", HMI_N5);
    send_hmi_command("n%d.val=0", HMI_N3);
    send_hmi_command("n%d.val=0", HMI_N4);
    send_data_to_hmi();

    Serial.println("{\"cmd\":\"home\",\"status\":\"done\",\"z_mm\":0}");
}

// ============================================================
// 命令: 开始扫描
// ============================================================
void cmd_scan_line(float x_mm, float y_mm, float res_mm, unsigned long speed) {
    if (sys_state.recording) {
        Serial.println("{\"cmd\":\"scan_line\",\"status\":\"already_running\"}");
        return;
    }

    sys_state.scan_area_x_mm = x_mm;
    sys_state.scan_area_y_mm = y_mm;
    sys_state.scan_resolution_mm = res_mm;
    sys_state.scan_speed = speed;
    sys_state.scan_target_z_mm = sys_state.z_position_mm + y_mm;

    start_recording();

    // 使能电机
#if MOTOR_ENABLED
    digitalWrite(Z_ENABLE_PIN, LOW);
    digitalWrite(Z_DIR_PIN, HIGH);     // 正向
    z_moving = true;
    last_step_us = micros();
#else
    Serial.println("[MOTOR] Skipped (MOTOR_ENABLED=0)");
#endif

    // 回复
    Serial.printf("{\"cmd\":\"scan_line\",\"status\":\"running\","
                   "\"area_x_mm\":%.1f,\"area_y_mm\":%.1f,"
                   "\"resolution_mm\":%.1f,\"speed\":%lu}\n",
                   x_mm, y_mm, res_mm, speed);
}

// ============================================================
// 命令: 停止
// ============================================================
void cmd_stop() {
    z_moving = false;
#if MOTOR_ENABLED
    digitalWrite(Z_ENABLE_PIN, HIGH);  // 禁用电机
#endif

    if (sys_state.recording) {
        stop_recording();
    }

    Serial.println("{\"cmd\":\"stop\",\"status\":\"stopped\"}");
}

// ============================================================
// 命令: 导出 (转发到上位机)
// ============================================================
void cmd_export() {
    // 将波形缓冲区和损伤记录以 JSON 发送给上位机
    // 上位机负责生成 CSV/PNG 文件

    JsonDocument doc;
    doc["cmd"] = "export_data";
    doc["sample_count"] = sys_state.sample_count;
    doc["elapsed_sec"] = sys_state.frozen_elapsed_sec;

    // 波形数据 (3通道, 紧凑数组)
    JsonArray waves = doc["waves"].to<JsonArray>();
    for (int ch = 0; ch < 3; ch++) {
        JsonArray chan = waves.add<JsonArray>();
        for (int i = 0; i < WAVE_BUF_SIZE; i++) {
            chan.add(wave_buffer[ch][i]);
        }
    }

    // 损伤记录
    JsonArray dmgs = doc["damages"].to<JsonArray>();
    for (int i = 0; i < DAMAGE_MAX_COUNT; i++) {
        if (damage_records[i].active) {
            JsonObject d = dmgs.add<JsonObject>();
            d["index"] = damage_records[i].index;
            d["angle"] = damage_records[i].angle_x10;
            d["width"] = damage_records[i].width_x10;
            d["axial"] = damage_records[i].axial_x10;
        }
    }

    serializeJson(doc, Serial);
    Serial.println();
}

// ============================================================
// 开始/停止录制
// ============================================================
void start_recording() {
    sys_state.recording = true;
    sys_state.recording_start_ms = millis();
    sys_state.sample_count = 0;
    wave_head = 0;
    memset(wave_buffer, 0, sizeof(wave_buffer));
    clear_damage_records();
    reset_wave_display();

    dmg_detect.in_damage = false;
    dmg_detect.entry_z_mm = 0;
    dmg_detect.damage_width_samples = 0;

    send_hmi_command("t%d.txt=\"\\xD5\\xFD\\xD4\\xDA\\xBC\\xC7\\xC2\\xBC\"", HMI_T1);  // 正在记录
    send_hmi_command("n%d.val=0", HMI_N3);
    send_hmi_command("n%d.val=0", HMI_N4);
}

void stop_recording() {
    sys_state.recording = false;
    sys_state.frozen_elapsed_sec = (millis() - sys_state.recording_start_ms) / 1000;

    send_hmi_command("t%d.txt=\"\\xCE\\xB4\\xBC\\xC7\\xC2\\xBC\"", HMI_T1);  // 未记录
}

// ============================================================
// 损伤检测
// ============================================================
void update_damage_detection() {
    // 只在录制时检测损伤
    if (!sys_state.recording) return;

    // 检查三探头是否低于阈值
    for (int p = 0; p < 3; p++) {
        float probe_mt = sys_state.probe_mT[p];
        bool below_threshold = (fabsf(probe_mt) < ALARM_THRESHOLD_MT);

        if (below_threshold && !dmg_detect.in_damage) {
            // 进入损伤状态
            dmg_detect.in_damage = true;
            dmg_detect.entry_z_mm = sys_state.z_position_mm;
            dmg_detect.damage_width_samples = 1;
            record_damage_entry((uint8_t)p);
        } else if (below_threshold && dmg_detect.in_damage) {
            // 持续损伤
            dmg_detect.damage_width_samples++;
        } else if (!below_threshold && dmg_detect.in_damage) {
            // 退出损伤状态
            dmg_detect.in_damage = false;
            // 更新最近一条损伤的宽度
            if (sys_state.damage_count > 0) {
                int idx = sys_state.damage_count - 1;
                damage_records[idx].width_x10 = (uint16_t)(dmg_detect.damage_width_samples
                                         * sys_state.scan_resolution_mm * 10.0f);
                sys_state.damage_dirty = true;
            }
            dmg_detect.damage_width_samples = 0;
        }
    }

    // 警报文字
    if (dmg_detect.in_damage) {
        send_hmi_command("t%d.txt=\"\\xBE\\xAF\\xB1\\xA8\\xA3\\xAC\\xBC\\xEC"
                         "\\xB2\\xE2\\xB5\\xBD\\xD2\\xEC\\xB3\\xA3\\xCA\\xFD\\xD6\\xB5\"", HMI_T2);
    } else {
        send_hmi_command("t%d.txt=\"\"", HMI_T2);
    }
}

void record_damage_entry(uint8_t probe_idx) {
    if (sys_state.damage_count >= DAMAGE_MAX_COUNT) return;

    int i = sys_state.damage_count;
    damage_records[i].index = sys_state.damage_count + 1;
    damage_records[i].angle_x10 = (uint16_t)((probe_idx * 120) * 10);  // 0°, 120°, 240°
    damage_records[i].width_x10 = 0;  // 退出损伤时更新
    damage_records[i].axial_x10 = (uint16_t)(sys_state.z_position_mm * 10.0f);
    damage_records[i].active = true;
    sys_state.damage_count++;
    sys_state.damage_dirty = true;
}

void clear_damage_records() {
    sys_state.damage_count = 0;
    sys_state.damage_dirty = true;   // 触发HMI清零显示
    for (int i = 0; i < DAMAGE_MAX_COUNT; i++) {
        damage_records[i].active = false;
        damage_records[i].index = 0;
        damage_records[i].angle_x10 = 0;
        damage_records[i].width_x10 = 0;
        damage_records[i].axial_x10 = 0;
    }
}

void push_damage_to_hmi() {
    for (int i = 0; i < DAMAGE_MAX_COUNT; i++) {
        if (damage_records[i].active) {
            send_hmi_command("n%d.val=%d", HMI_DMG_INDEX_BASE + i, damage_records[i].index);
            send_hmi_command("n%d.val=%d", HMI_DMG_ANGLE_BASE + i, damage_records[i].angle_x10);
            send_hmi_command("n%d.val=%d", HMI_DMG_WIDTH_BASE + i, damage_records[i].width_x10);
            send_hmi_command("n%d.val=%d", HMI_DMG_AXIAL_BASE + i, damage_records[i].axial_x10);
        } else {
            // 不活跃行清零显示(仅在dirty时发送, 避免每帧28条指令)
            send_hmi_command("n%d.val=0", HMI_DMG_INDEX_BASE + i);
            send_hmi_command("n%d.val=0", HMI_DMG_ANGLE_BASE + i);
            send_hmi_command("n%d.val=0", HMI_DMG_WIDTH_BASE + i);
            send_hmi_command("n%d.val=0", HMI_DMG_AXIAL_BASE + i);
        }
    }
    sys_state.damage_dirty = false;
}

// ============================================================
// 清空波形显示
// ============================================================
void reset_wave_display() {
    // 清空s1/s2/s3单通道 (ID=7,8,9)
    send_hmi_command("cle %d,0", HMI_S1);
    send_hmi_command("cle %d,0", HMI_S2);
    send_hmi_command("cle %d,0", HMI_S3);
}

// ============================================================
// 电机脉冲循环 (在 loop 中非阻塞调用)
// ============================================================
void step_motor_loop() {
    if (!z_moving) return;
#if MOTOR_ENABLED

    // 步进脉冲生成 (非阻塞)
    unsigned long now_us = micros();
    unsigned long step_interval_us = 1000000UL / sys_state.scan_speed;

    if (now_us - last_step_us >= step_interval_us) {
        last_step_us = now_us;

        // 脉冲
        digitalWrite(Z_STEP_PIN, HIGH);
        delayMicroseconds(5);
        digitalWrite(Z_STEP_PIN, LOW);

        // 更新位置
        sys_state.z_position_mm += (1.0f / Z_STEPS_PER_MM);

        // 检查是否到达目标位置
        if (sys_state.z_position_mm >= sys_state.scan_target_z_mm) {
            cmd_stop();
        }
    }
#endif
}

// ============================================================
// Arduino 入口
// ============================================================
void setup() {
    // ====================================================
    // 第一步: 初始化 HMI 屏 (最关键, 用于调试输出)
    // ====================================================
    Serial1.begin(HMI_BAUDRATE, SERIAL_8N1, HMI_RX_PIN, HMI_TX_PIN);
    delay(200);

    // 立即在 HMI 屏上显示启动标记 — 如果屏幕显示 "BOOT OK" 说明 ESP32 正常运行
    Serial1.print("page 0\xFF\xFF\xFF");
    delay(100);
    Serial1.print("t1.txt=\"BOOT OK\"\xFF\xFF\xFF");
    delay(100);

    // ====================================================
    // 诊断: 紧跟BOOT OK后测试 n0/n1/n2/波形 (init之前)
    // 用与BOOT OK完全相同的 Serial1.print() + 内嵌\\xFF 方式
    // ====================================================
    Serial1.print("n0.val=555\xFF\xFF\xFF");
    delay(200);
    Serial1.print("n1.val=666\xFF\xFF\xFF");
    delay(200);
    Serial1.print("n2.val=777\xFF\xFF\xFF");
    delay(200);
    // 波形测试 — s1=6, s2=7, s3=8
    Serial1.print("cle 6,0\xFF\xFF\xFF");
    delay(50);
    Serial1.print("add 6,0,30\xFF\xFF\xFF");
    delay(50);
    Serial1.print("add 6,0,60\xFF\xFF\xFF");
    delay(50);
    Serial1.print("add 7,0,50\xFF\xFF\xFF");
    delay(50);
    Serial1.print("add 7,0,70\xFF\xFF\xFF");
    delay(50);
    Serial1.print("add 8,0,40\xFF\xFF\xFF");
    delay(50);
    Serial1.print("add 8,0,80\xFF\xFF\xFF");
    delay(500);

    // ====================================================
    // 第二步: USB 串口 (可能不可见, 不影响系统功能)
    // ====================================================
    Serial.begin(115200);
    delay(3000);  // 等待 USB CDC 枚举

    Serial.println();
    Serial.println("=== Pipeline MFL Detection System ===");
    Serial.println("ESP32-S3 Main Controller Booting...");
    Serial.printf("Firmware built: %s %s\n", __DATE__, __TIME__);

    init_hardware();

    Serial.println("System ready. Waiting for commands...\n");
}

void loop() {
    // --- 处理 USB 上位机命令 ---
    static String usb_rx_buffer;
    while (Serial.available()) {
        char c = Serial.read();
        if (c == '\n' || c == '\r') {
            if (usb_rx_buffer.length() > 0) {
                process_json_command(usb_rx_buffer.c_str());
                usb_rx_buffer = "";
            }
        } else {
            usb_rx_buffer += c;
        }
    }

    // --- 处理 HMI 按钮事件 ---
    // HMI 屏通过 prints 发送 JSON (不带换行符), 用超时判定结束
    while (Serial1.available()) {
        char c = Serial1.read();
        hmi_rx_buffer += c;
        hmi_last_byte_ms = millis();
    }
    if (hmi_rx_buffer.length() > 0 && (millis() - hmi_last_byte_ms > 10)) {
        process_json_command(hmi_rx_buffer.c_str());
        hmi_rx_buffer = "";
    }

    // --- 录制状态: 定时采样 ---
    if (sys_state.recording) {
        static unsigned long last_sample_ms = 0;
        unsigned long now = millis();

        if (!sys_state.recording_paused && (now - last_sample_ms >= SAMPLE_INTERVAL_MS)) {
            last_sample_ms = now;

            // 读取传感器
            read_all_probes();

            // 写入波形缓冲区
            for (int ch = 0; ch < 3; ch++) {
                wave_buffer[ch][wave_head] = (int16_t)(sys_state.probe_mT[ch] * 100.0f);
            }
            push_wave_to_hmi();
            wave_head = (wave_head + 1) % WAVE_BUF_SIZE;

            // 采样计数
            sys_state.sample_count++;

            // 损伤检测
            update_damage_detection();

            // 更新 HMI
            send_data_to_hmi();
        }

        // 暂停中: 冻结采样但保持显示刷新
        if (sys_state.recording_paused && (now - last_sample_ms >= 1000)) {
            last_sample_ms = now;
            send_data_to_hmi();  // 刷新 n3/n4/n5 等静态值
        }

        // 电机步进 (非阻塞)
        step_motor_loop();
    }

    // --- 非录制状态: 慢速更新 ---
    static unsigned long last_slow_update = 0;
    if (!sys_state.recording && (millis() - last_slow_update > 1000)) {
        last_slow_update = millis();

        read_all_probes();
        send_data_to_hmi();

        // 调试输出: 原始 ADC 和磁场值
        if (HMI_DEBUG_RAW) {
            static unsigned long last_debug_ms = 0;
            if (millis() - last_debug_ms > 2000) {
                last_debug_ms = millis();
                Serial.printf("[RAW] ADC: %+d/%+d/%+d  "
                               "mT: %.1f/%.1f/%.1f\n",
                               sys_state.raw_vout[0], sys_state.raw_vout[1], sys_state.raw_vout[2],
                               sys_state.probe_mT[0], sys_state.probe_mT[1], sys_state.probe_mT[2]);
            }
        }
    }
}
