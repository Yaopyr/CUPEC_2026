""".docx 实验报告生成器。

将固定章节 + AI 生成章节组合输出为 Word 文档，
包含表格和不确定度分析公式。
排版规范：标题加粗居中，表格全文居中对齐，字号统一。
"""

from dataclasses import dataclass
from typing import Optional
import re

from docx import Document
from docx.shared import Inches, Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml.ns import qn, nsdecls
from docx.oxml import parse_xml

from app.utils.logger import logger


# ── 固定章节模板 ──

@dataclass
class _FixedSection:
    heading: str
    body: str


_FIXED_SECTIONS = [
    _FixedSection(
        "一、实验目的",
        "1. 掌握基于 TMR 传感器的管道漏磁检测原理与方法\n"
        "2. 学习双电机螺旋扫描平台的工作原理及操作方法\n"
        "3. 通过 Bz 分量正负双峰特征实现管道表面缺陷的定位、分类与评估\n"
        "4. 利用三阵列传感器交叉验证技术提高缺陷检测的可信度",
    ),
    _FixedSection(
        "二、实验仪器",
        "",  # 表格单独处理
    ),
    _FixedSection(
        "三、实验原理",
        "3.1 管道漏磁检测原理\n\n"
        "管道漏磁检测与平板探伤的物理机制一致：铁磁性管壁被磁化后，"
        "缺陷处磁感线泄漏形成漏磁场。区别在于管道为曲面结构，检测需沿两个维度进行：\n\n"
        "• 环向（极向）：传感器绕管道内壁旋转扫描，获取 Bz(θ) 随极向角度的变化\n"
        "• 轴向：每完成一次环向扫描，探头沿管道轴向步进\n\n"
        "3.2 Bz 分量的核心作用\n\n"
        "根据磁偶极子模型，Bz（法向分量）在缺陷两侧呈现正负双峰特征：\n\n"
        "• 正峰位置 → 缺陷左边缘\n"
        "• 负峰位置 → 缺陷右边缘\n"
        "• 双峰间距 → 缺陷宽度\n\n"
        "这一规律在管道曲面上同样成立，只需将角度间距换算为弧长即可。\n\n"
        "3.3 三阵列传感器布局\n\n"
        "三个 TMR 传感器以 120° 等间隔环向布置，每个传感器独立配备 "
        "U 型永磁体磁化单元。三通道同步采样，单次环向扫描即可获取管道全周漏磁场分布。",
    ),
    _FixedSection(
        "四、实验内容",
        "1. 设备就位，将设备放置在平稳的实验台上，确保周围没有强磁干扰源\n"
        "2. 安装被测样品，将待检测的金属样品放置到扫描区域，样品放在管道预留槽口内，确保样件与管道槽口平行\n"
        "3. 检查探头，检查旋转探头组件，确认三个传感器表面清洁无污渍，旋转平台周围无杂物扰动转动\n"
        "4. 上电，打开设备电源，将 Type-C 线连接到电脑，注意观察电源指示灯亮起\n"
        "5. 启动上位机软件，打开上位机程序，选择对应设备，点击串口连接按钮，连接成功后状态栏显示已连接\n"
        "6. 设置扫描参数，在控制面板中输入扫描行程、步距和旋转速度，并确认三个通道的死区阈值、尖峰判定系数和 EMA 平滑系数\n"
        "7. 启动扫描，点击开始扫描按钮，系统将初始化扫描参数并开始自动螺旋扫描——丝杆电机开始运动，每推进一毫米暂停一下，旋转电机在管道内顺逆时针交替旋转\n"
        "8. 查看分析结果，查看极坐标图清晰展现缺陷情况并与实物基本保持一致；查看截面曲线（可选择按丝杆位置分类或按角度分类），展现磁场径向或周向的变化情况；查看缺陷识别板块，智能检测算法根据检测结果展现缺陷范围跨度、峰值和伤痕类型，并根据三传感器交叉验证结果评估置信度\n"
        "9. 用退磁器全域扫过试样，消除剩磁",
    ),
]

_EQUIPMENT_TABLE = [
    ("仪器", "型号/参数", "用途"),
    ("主控芯片", "ESP32-S3", "电机控制 + 传感器数据采集"),
    ("TMR 传感器 ×3", "TMR2652，灵敏度 10.89 mV/Gs", "管壁 Bz 磁场信号检测"),
    ("ADC ×2", "ADS1115，16-bit，860 SPS", "传感器电压数字化"),
    ("丝杆步进电机", "1.8°，4细分，800 步/mm", "轴向进给（精度 0.00125 mm/步）"),
    ("旋转步进电机", "1.8°，4细分，27:1 减速，60 步/°", "周向旋转（精度 0.0167°/步）"),
    ("U 型永磁体", "×3 组（每组 2 块，共 6 块）", "管壁局部磁化"),
    ("上位机", "Python + PyQt6", "实时显示 + AI 分析报告生成"),
]

TABLE_FONT_SIZE = Pt(10)
NORMAL_FONT_SIZE = Pt(11)


# ════════════════════════════════════════
# OMML 公式（Word 原生公式，可在 Word / MathType 中编辑）
# ════════════════════════════════════════

def _mr(t: str, italic: bool = False) -> str:
    """构造 OMML 数学运行，英文用 Times New Roman。"""
    ital = "<w:i/>" if italic else ""
    return (
        f'<m:r><w:rPr><w:rFonts w:ascii="Times New Roman" '
        f'w:hAnsi="Times New Roman" w:eastAsia="宋体"/>{ital}</w:rPr>'
        f'<m:t xml:space="preserve">{t}</m:t></m:r>'
    )


def _v(t: str) -> str:
    """斜体变量（如 u, s, x, a, t, U）。"""
    return _mr(t, italic=True)


def _n(t: str) -> str:
    """正常体数字/符号（如 1, 2, =, ×, −）。"""
    return _mr(t, italic=False)


def _msub(base: str, sub: str) -> str:
    return f"<m:sSub><m:e>{base}</m:e><m:sub>{sub}</m:sub></m:sSub>"


def _msup(base: str, sup: str) -> str:
    return f"<m:sSup><m:e>{base}</m:e><m:sup>{sup}</m:sup></m:sSup>"


def _mfrac(num: str, den: str) -> str:
    return f"<m:f><m:num>{num}</m:num><m:den>{den}</m:den></m:f>"


def _mrad(e: str) -> str:
    """平方根（隐藏根指数 2）。"""
    return (
        '<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr>'
        f"<m:deg/><m:e>{e}</m:e></m:rad>"
    )


def _mdparen(e: str) -> str:
    """圆括号。"""
    return (
        '<m:d><m:dPr><m:begChr m:val="("/><m:endChr m:val=")"/></m:dPr>'
        f"<m:e>{e}</m:e></m:d>"
    )


def _mbar(e: str) -> str:
    """上划线（x̄）。"""
    return (
        '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>'
        f"<m:e>{e}</m:e></m:bar>"
    )


def _mnary(e: str, sub: str, sup: str) -> str:
    """求和符号 Σ。"""
    return (
        '<m:nary><m:naryPr><m:chr m:val="∑"/><m:limLoc m:val="subSup"/>'
        f"</m:naryPr><m:sub>{sub}</m:sub><m:sup>{sup}</m:sup>"
        f"<m:e>{e}</m:e></m:nary>"
    )


# 6 个不确定度分析公式
_xbar = _mbar(_v("x"))

_EQ1 = (
    _msub(_v("u"), _n("A")) + _n(" = ") + _msub(_v("s"), _xbar) + _n(" = ")
    + _mrad(_mfrac(
        _mnary(_msup(_mdparen(_msub(_v("x"), _n("i")) + _n(" − ") + _xbar),
                     _n("2")),
               _n("i=1"), _n("n")),
        _mdparen(_n("n") + _mdparen(_n("n − 1")))))
)

_EQ2 = (
    _msub(_v("U"), _n("A95")) + _n(" = ")
    + _msub(_v("u"), _n("A")) + _n(" × ") + _msub(_v("t"), _n("0.95"))
    + _mdparen(_n("5")) + _n(" = ")
    + _msub(_v("u"), _n("A")) + _n(" × 2.5706")
)

_EQ3 = (
    _msub(_v("u"), _n("Bi")) + _n(" = ")
    + _mfrac(_msub(_v("a"), _n("i")), _mrad(_n("3")))
)

_EQ4 = (
    _msub(_v("u"), _n("C")) + _n(" = ")
    + _mrad(_mdparen(
        _msup(_msub(_v("u"), _n("A")), _n("2"))
        + _n(" + ")
        + _msup(_msub(_v("u"), _n("B")), _n("2"))))
)

_EQ5 = (
    _msub(_v("U"), _n("95")) + _n(" = ")
    + _msub(_v("u"), _n("C")) + _n(" × ") + _msub(_v("t"), _n("0.95"))
    + _mdparen(_n("5")) + _n(" = ")
    + _msub(_v("u"), _n("C")) + _n(" × 2.5706")
)

_EQ6 = (
    _n("峰值") + _n(" = ") + _xbar + _n(" ± ")
    + _msub(_v("U"), _n("95")) + _n("  (Gs)")
)


def _formula_para(body: str) -> str:
    """构造居中公式段落 XML。"""
    return (
        f'<w:p {nsdecls("m", "w")}>'
        f'<m:oMathPara><m:oMath>{body}</m:oMath></m:oMathPara>'
        f'</w:p>'
    )


# 占位符 → 公式段落 XML（AI 在 6.2 节用 【公式1】~【公式6】 引用）
_EQUATIONS: dict[str, str] = {
    "公式1": _formula_para(_EQ1),
    "公式2": _formula_para(_EQ2),
    "公式3": _formula_para(_EQ3),
    "公式4": _formula_para(_EQ4),
    "公式5": _formula_para(_EQ5),
    "公式6": _formula_para(_EQ6),
}

# 6.3 缺陷分析补充说明的加粗标签
_LABELS = ("Bz 双峰特征", "成因推测", "复查建议")


def _match_formula_text(line: str) -> str | None:
    """兜底识别 AI 输出的纯文本公式，返回对应占位符 key。

    当 AI 违反提示词规则、直接输出公式文本时，
    将其整行替换为 OMML 公式，避免纯文本公式进入 docx。
    """
    s = re.sub(r"\s+", "", line)
    if not s:
        return None
    # 公式1：uA = s(x̄) = √[...]（含 s(x̄) 与 √）
    if re.search(r"u[A_]?A=s\(?x̄\)?=√", s):
        return "公式1"
    # 公式2：UA95 = ...（含 U_A95/UA95 与 2.5706）
    if re.search(r"U[A_]?A95=", s) and "2.5706" in s:
        return "公式2"
    # 公式3：uBi = ai/√3 或 uB = a/√3
    if re.search(r"u[A_]?B[A_]?i?=a[A_]?i?/√", s) or re.search(r"u[A_]?B=√", s):
        return "公式3"
    # 公式4：uC = √(uA² + uB²)
    if re.search(r"u[A_]?C=√", s) and "²" in s:
        return "公式4"
    # 公式5：U95 = uC × ...（兼容 U₉₅ 下标 与 U95 ASCII）
    if re.search(r"U[₉9₅5][₅5]?=", s) and "2.5706" in s:
        return "公式5"
    # 公式6：峰值 = x̄ ± U₉₅ ...
    if s.startswith("峰值") and "=" in s and ("x̄" in s or "U" in s):
        return "公式6"
    return None


class DocxExporter:
    """.docx 实验报告导出器。

    生成包含固定 1~4 章 + AI 生成 5~6 章的完整 Word 报告。
    所有表格单元格水平+垂直居中，字号统一。
    """

    def __init__(self) -> None:
        self._doc = Document()

    def export(self, ai_chapters_5_6: str, output_path: str) -> None:
        self._doc = Document()
        self._setup_styles()

        # 标题
        title = self._doc.add_heading("MFL 磁场扫描实验报告", level=0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER

        # 写入固定章节 1~4
        self._write_fixed_chapters()

        # 写入 AI 生成章节 5~6
        self._write_ai_chapters(ai_chapters_5_6)

        self._doc.save(output_path)
        logger.info(f"Docx exported: {output_path}")

    def _setup_styles(self) -> None:
        style = self._doc.styles["Normal"]
        font = style.font
        font.name = "宋体"
        font.size = NORMAL_FONT_SIZE
        style.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

        for section in self._doc.sections:
            section.top_margin = Cm(2.54)
            section.bottom_margin = Cm(2.54)
            section.left_margin = Cm(3.18)
            section.right_margin = Cm(3.18)

    # ════════════════════════════════════════
    # 固定章节
    # ════════════════════════════════════════

    def _write_fixed_chapters(self) -> None:
        for i, sec in enumerate(_FIXED_SECTIONS):
            h = self._doc.add_heading(sec.heading, level=1)
            self._format_heading(h)

            if i == 1:  # 实验仪器 — 表格
                self._add_equipment_table()
            else:
                for line in sec.body.strip().split("\n"):
                    line = line.strip()
                    if not line:
                        continue
                    if line.startswith("•"):
                        p = self._doc.add_paragraph(line, style="List Bullet")
                    else:
                        p = self._doc.add_paragraph(line)
                    self._format_para(p)

    def _add_equipment_table(self) -> None:
        table = self._add_centered_table(
            rows=len(_EQUIPMENT_TABLE), cols=3,
            header=True,
        )
        for i, (c1, c2, c3) in enumerate(_EQUIPMENT_TABLE):
            row = table.rows[i]
            for j, text in enumerate([c1, c2, c3]):
                self._set_cell_text(row.cells[j], text, bold=(i == 0))

    # ════════════════════════════════════════
    # AI 生成章节
    # ════════════════════════════════════════

    def _write_ai_chapters(self, text: str) -> None:
        """解析 AI 生成的 Markdown 并写入 docx。

        兼容多种章节标题写法：
            ## 五、数据记录
            **五、数据记录**
            五、数据记录
        """
        # 章节标题识别：可选 # 前缀、可选 ** 加粗、以 "五、"/"六、" 开头
        chapter_re = re.compile(
            r"^\s*(#{1,3}\s*)?(\*{0,2})\s*([五六]、[^\n]*?)\s*\*{0,2}\s*$")

        chapters: list[tuple[str, str]] = []
        cur_heading: str | None = None
        cur_lines: list[str] = []

        for line in text.split("\n"):
            m = chapter_re.match(line)
            if m and m.group(3).strip():
                if cur_heading is not None:
                    chapters.append(
                        (cur_heading, "\n".join(cur_lines).strip()))
                cur_heading = m.group(3).strip()
                cur_lines = []
            else:
                if cur_heading is not None:
                    cur_lines.append(line)

        if cur_heading is not None:
            chapters.append((cur_heading, "\n".join(cur_lines).strip()))

        if not chapters:
            # 回退：直接写入全文
            self._write_content_blocks(text)
            return

        for heading_text, body in chapters:
            h = self._doc.add_heading(heading_text, level=1)
            self._format_heading(h)
            if body:
                self._write_content_blocks(body)

    def _write_content_blocks(self, text: str) -> None:
        """将内容块写入 docx：表格优先，其余为段落。"""
        lines = text.split("\n")
        i = 0
        in_table = False
        table_rows = []

        while i < len(lines):
            line = lines[i].strip()

            # 空行 → 结束当前表格
            if not line:
                if in_table:
                    self._add_centered_table_from_md(table_rows)
                    table_rows = []
                    in_table = False
                i += 1
                continue

            # 表格行
            if "|" in line and line.startswith("|"):
                if not in_table:
                    in_table = True
                    table_rows = []
                table_rows.append(line)
                i += 1
                continue

            # 非表格行 → 先关闭已缓冲的表格
            if in_table:
                self._add_centered_table_from_md(table_rows)
                table_rows = []
                in_table = False
                continue

            # 子标题 (### 5.1 / ### 6.1 ...)
            if line.startswith("### ") or line.startswith("#### "):
                level = 3 if line.startswith("#### ") else 2
                h2 = self._doc.add_heading(
                    line.lstrip("# ").strip(), level=level)
                self._format_heading(h2)
                i += 1
                continue

            # OMML 公式占位符（支持行内出现，如 "计算结果 uA = 0.123 Gs。【公式1】"）
            m_eq = re.search(r"【(公式[1-6])】", line)
            if m_eq:
                eq_key = m_eq.group(1)
                rest = re.sub(r"【公式[1-6]】", "", line).strip()
                if rest:
                    # 剩余说明文字中若仍有纯文本公式 → 也替换为 OMML
                    eq_rest = _match_formula_text(rest)
                    if eq_rest:
                        self._add_equation(eq_rest)
                    else:
                        p = self._doc.add_paragraph(self._strip_md(rest))
                        self._format_para(p)
                self._add_equation(eq_key)
                i += 1
                continue

            # 兜底：AI 直接输出的纯文本公式 → 替换为 OMML 公式
            eq_key = _match_formula_text(line)
            if eq_key:
                self._add_equation(eq_key)
                i += 1
                continue

            # 普通段落
            if line.startswith(">"):
                line = line.lstrip("> ").strip()
                p = self._doc.add_paragraph(line)
                p.paragraph_format.left_indent = Cm(1)
                if p.runs:
                    p.runs[0].font.color.rgb = RGBColor(0x66, 0x66, 0x66)
                    p.runs[0].font.italic = True
            elif line.startswith("•") or line.startswith("- "):
                text = line.lstrip("•- ").strip()
                p = self._doc.add_paragraph(style="List Bullet")
                # 缺陷分析补充说明：标签加粗（Bz 双峰特征 / 成因推测 / 复查建议）
                label_match = None
                for label in _LABELS:
                    if text.startswith(label + "："):
                        label_match = label
                        break
                if label_match:
                    r1 = p.add_run(label_match + "：")
                    r1.bold = True
                    r1.font.size = NORMAL_FONT_SIZE
                    r2 = p.add_run(text[len(label_match) + 1:])
                    r2.font.size = NORMAL_FONT_SIZE
                else:
                    run = p.add_run(text)
                    run.font.size = NORMAL_FONT_SIZE
            else:
                p = self._doc.add_paragraph(self._strip_md(line))
            self._format_para(p)
            i += 1

        # 收尾表格
        if in_table:
            self._add_centered_table_from_md(table_rows)

    def _add_equation(self, key: str) -> None:
        """在文档末尾插入 OMML 公式段落（居中）。"""
        xml = _EQUATIONS.get(key)
        if not xml:
            logger.warning(f"Unknown equation placeholder: {key}")
            return
        para_el = parse_xml(xml)
        # 插入到当前最后一个段落之后
        if self._doc.paragraphs:
            self._doc.paragraphs[-1]._p.addnext(para_el)
        else:
            last = self._doc.add_paragraph()._p
            last.addnext(para_el)

    # ════════════════════════════════════════
    # 表格工具（统一样式）
    # ════════════════════════════════════════

    def _add_centered_table(self, rows: int, cols: int,
                            header: bool = False):
        """创建居中表格。"""
        table = self._doc.add_table(rows=rows, cols=cols, style="Table Grid")
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        return table

    def _set_cell_text(self, cell, text: str, bold: bool = False,
                       table_cols: int = 1) -> None:
        """设置单元格文本：统一字号/字体 + 自动对齐。

        对齐规则（表头始终居中）：
        - 列数 ≤ 3（参数/文字型表格，如实验仪器、扫描参数）→ 数据行左对齐
        - 列数 > 3（数值型表格）→ 长文本左对齐，短数值居中
        """
        cell.text = ""
        p = cell.paragraphs[0]
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        if bold:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif table_cols <= 3 or len(text) > 8:
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        else:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(text)
        run.font.size = TABLE_FONT_SIZE
        run.font.bold = bold
        # 字体：英文 Times New Roman + 中文宋体
        run.font.name = "Times New Roman"
        if run._element.rPr is not None and run._element.rPr.rFonts is not None:
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    def _add_centered_table_from_md(self, rows: list) -> None:
        """将 Markdown 表格转为居中 docx 表格。"""
        if not rows:
            return

        parsed = []
        for row in rows:
            cells = [c.strip() for c in row.split("|")]
            cells = [c for c in cells if c]
            if cells and all(
                c.replace("-", "").replace(":", "").strip() == ""
                for c in cells
            ):
                continue  # 跳过分隔行
            parsed.append(cells)

        if not parsed:
            return

        cols = max(len(r) for r in parsed)
        table = self._add_centered_table(rows=len(parsed), cols=cols)

        for i, row_data in enumerate(parsed):
            row = table.rows[i]
            for j, val in enumerate(row_data):
                if j >= cols:
                    break
                self._set_cell_text(
                    row.cells[j],
                    self._strip_md(val),
                    bold=(i == 0),
                    table_cols=cols,
                )

    # ════════════════════════════════════════
    # 格式工具
    # ════════════════════════════════════════

    @staticmethod
    def _format_heading(h) -> None:
        """统一标题格式：加粗。"""
        for run in h.runs:
            run.bold = True

    @staticmethod
    def _strip_md(text: str) -> str:
        text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
        text = re.sub(r"\*(.+?)\*", r"\1", text)
        text = re.sub(r"`(.+?)`", r"\1", text)
        return text

    @staticmethod
    def _format_para(p) -> None:
        p.paragraph_format.space_after = Pt(6)
        p.paragraph_format.line_spacing = 1.5
