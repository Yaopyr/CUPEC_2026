"""Offline intelligent-analysis page and DOCX locator tests."""

from __future__ import annotations

import base64
from pathlib import Path
import sys
import zipfile

from PyQt6.QtWidgets import QLineEdit
from PyQt6.QtTest import QTest

from app.panels.agent_analysis import (
    AgentAnalysisInterface,
    OfflineReportAssistant,
)
from app.main_window import SettingsInterface
from app.utils.docx_preview import (
    PreparedReportError,
    extract_docx_preview,
    find_prepared_report,
)


_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
    "/x8AAusB9Wl2nAAAAABJRU5ErkJggg=="
)


def _make_docx(path: Path) -> None:
    document = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
 <w:body>
  <w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr>
    <w:r><w:t>离线实验报告</w:t></w:r></w:p>
  <w:p><w:r><w:t>报告正文内容。</w:t></w:r></w:p>
  <w:p><w:r><w:drawing><a:blip r:embed="rId1"/></w:drawing></w:r></w:p>
  <w:tbl>
   <w:tr><w:tc><w:p><w:r><w:t>参数</w:t></w:r></w:p></w:tc>
         <w:tc><w:p><w:r><w:t>值</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>点数</w:t></w:r></w:p></w:tc>
         <w:tc><w:p><w:r><w:t>2541</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
 </w:body>
</w:document>"""
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1"
  Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
  Target="media/image1.png"/>
</Relationships>"""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("word/_rels/document.xml.rels", rels)
        archive.writestr("word/media/image1.png", _PNG_1X1)


def test_find_unique_report_and_parse_preview(tmp_path: Path):
    ai_dir = tmp_path / "ai"
    ai_dir.mkdir()
    report = ai_dir / "prepared.docx"
    _make_docx(report)
    (ai_dir / "~$ignored.docx").write_bytes(b"temporary")

    assert find_prepared_report([tmp_path]) == report
    preview = extract_docx_preview(report)
    assert preview.title == "离线实验报告"
    assert preview.paragraph_count == 3
    assert preview.table_count == 1
    assert preview.image_count == 1
    assert "报告正文内容" in preview.text
    assert "<table>" in preview.html
    assert "data:image/png;base64," in preview.html


def test_frozen_app_finds_ai_next_to_executable(
    monkeypatch, tmp_path: Path
):
    ai_dir = tmp_path / "ai"
    ai_dir.mkdir()
    report = ai_dir / "prepared.docx"
    _make_docx(report)
    executable = tmp_path / "CUPEC_Controller.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable))

    assert find_prepared_report() == report


def test_frozen_lookup_ignores_cwd(monkeypatch, tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[2]
    assert (repo_root / "ai").is_dir()
    ai_dir = tmp_path / "ai"
    ai_dir.mkdir()
    report = ai_dir / "prepared.docx"
    _make_docx(report)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "CUPEC_Controller.exe"))
    monkeypatch.chdir(repo_root)

    assert find_prepared_report() == report


def test_prepared_report_prefers_nearest_ai_directory(tmp_path: Path):
    near = tmp_path / "near"
    far = tmp_path / "far"
    for root, name in ((near, "near.docx"), (far, "far.docx")):
        (root / "ai").mkdir(parents=True)
        _make_docx(root / "ai" / name)

    assert find_prepared_report([near, far]) == near / "ai" / "near.docx"


def test_find_report_rejects_missing_or_multiple(tmp_path: Path):
    ai_dir = tmp_path / "ai"
    ai_dir.mkdir()
    try:
        find_prepared_report([tmp_path])
    except PreparedReportError as exc:
        assert "未找到" in str(exc)
    else:
        raise AssertionError("missing report must fail")

    _make_docx(ai_dir / "one.docx")
    _make_docx(ai_dir / "two.docx")
    try:
        find_prepared_report([tmp_path])
    except PreparedReportError as exc:
        assert "多个 DOCX" in str(exc)
    else:
        raise AssertionError("multiple reports must fail")


def test_agent_page_is_offline_and_exports_copy(
    qapp, monkeypatch, tmp_path: Path
):
    ai_dir = tmp_path / "ai"
    ai_dir.mkdir()
    source = ai_dir / "prepared.docx"
    _make_docx(source)

    page = AgentAnalysisInterface()
    assistant = page.assistant
    assert page.NAV_TITLE == "智能体分析"
    assert assistant.REPORT_DELAY_MS == 6000
    assert page.findChildren(QLineEdit) == []
    assert not hasattr(assistant, "_input")
    assert not hasattr(assistant, "_send_btn")
    assert not hasattr(assistant, "_analyze_btn")
    assert assistant._bubbles[0].text() == "智能体已就绪"
    assert assistant._import_btn.text() == "导入数据"
    assert assistant._report_btn.text() == "实验报告"
    assert assistant._report_btn.isEnabled() is False

    monkeypatch.setattr(
        "app.panels.agent_analysis.find_prepared_report",
        lambda: source,
    )
    data_path = tmp_path / "scan.csv"
    data_path.write_text(
        "X(mm),Y(mm),BZ(Gs)\n"
        "0,0,10\n1,0,11\n0,1,12\n1,1,13\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.panels.agent_analysis.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(data_path), "CSV 文件 (*.csv)"),
    )
    assistant._import_btn.click()
    qapp.processEvents()
    assert assistant._data_path == data_path
    assert assistant._report_btn.isEnabled() is True
    assert len(assistant._bubbles) == 1
    assert all(
        "scan.csv" not in bubble.text()
        and "4 行" not in bubble.text()
        for bubble in assistant._bubbles
    )

    assistant.REPORT_DELAY_MS = 1
    assistant._report_btn.click()
    QTest.qWait(30)
    qapp.processEvents()

    assert len(assistant._report_cards) == 1
    assert "离线实验报告" in assistant._report_views[0].toHtml()

    target = tmp_path / "exported.docx"
    monkeypatch.setattr(
        "app.panels.agent_analysis.QFileDialog.getSaveFileName",
        lambda *_args, **_kwargs: (str(target), "Word 文档 (*.docx)"),
    )
    monkeypatch.setattr(
        "app.panels.agent_analysis.notify_success",
        lambda *_args, **_kwargs: None,
    )
    assistant._export_report_copy()

    assert target.read_bytes() == source.read_bytes()
    page.shutdown()
    page.close()


def test_report_cannot_run_without_import(qapp, monkeypatch):
    assistant = OfflineReportAssistant()
    report_calls = []
    monkeypatch.setattr(
        "app.panels.agent_analysis.find_prepared_report",
        lambda: report_calls.append(True),
    )
    try:
        assert assistant._report_btn.isEnabled() is False
        assistant._report_btn.click()
        qapp.processEvents()
        assert report_calls == []
        assert assistant._report_cards == []
    finally:
        assistant.shutdown()
        assistant.close()


def test_settings_keeps_ai_configuration_ui(qapp):
    settings = SettingsInterface()
    try:
        assert settings._ai_url_edit is not None
        assert settings._ai_key_edit is not None
        assert settings._ai_model_edit is not None
        assert settings._ai_system_prompt is not None
        assert settings._ai_analysis_prompt is not None
    finally:
        settings.close()
