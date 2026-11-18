import time

from app.ui.panels.ai_panel import AIPanel


def test_analysis_done_builds_full_report(qapp):
    p = AIPanel()
    p._on_analysis_done("## 五、数据记录\n\n内容")
    assert p._report_text.startswith("一、实验目的")
    assert "## 五、数据记录" in p._report_text
    assert p._btn_export.isEnabled()


def test_markdown_table_rendered():
    html = AIPanel._simple_md_to_html("| A | B |\n|---|---|\n| 1 | 2 |")
    assert "<table>" in html
    assert "<td>1</td>" in html


def test_chat_error_rolls_back_user_message(qapp):
    p = AIPanel()
    p._chat_messages = [{"role": "user", "content": "问题"}]
    p._on_chat_error("网络错误")
    assert p._chat_messages == []
    assert "网络错误" in p._result_view.toPlainText()


def test_test_connection_runs_off_gui_thread(qapp):
    """连通性测试在后台线程执行，完成后恢复按钮并显示成功状态。"""
    class FakeClient:
        def is_configured(self):
            return True

        def test_connection(self):
            return "连接成功"

    p = AIPanel()
    p._client = FakeClient()

    p._on_test_connection()

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not p._btn_test.isEnabled():
        qapp.processEvents()
        time.sleep(0.01)

    assert p._btn_test.isEnabled()
    assert "连接成功" in p._lbl_status.text()
