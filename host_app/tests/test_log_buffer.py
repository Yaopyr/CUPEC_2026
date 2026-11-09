import logging
from app.utils.log_buffer import LogBuffer, LogBufferHandler

def test_snapshot_and_since():
    buf = LogBuffer(capacity=10)
    buf.append("a"); buf.append("b")
    assert buf.snapshot() == ["a", "b"]
    items, cursor = buf.since(1)
    assert items == ["b"] and cursor == 2
    assert buf.since(cursor) == ([], 2)

def test_capacity_drops_oldest():
    buf = LogBuffer(capacity=3)
    for i in range(5):
        buf.append(str(i))
    assert buf.snapshot() == ["2", "3", "4"]
    items, _ = buf.since(0)      # 游标已被丢弃，返回当前全部
    assert items == ["2", "3", "4"]

def test_handler_writes_buffer():
    buf = LogBuffer()
    handler = LogBufferHandler(buf)
    logging.getLogger("t").addHandler(handler)
    logging.getLogger("t").setLevel(logging.INFO)
    logging.getLogger("t").info("hello")
    assert any("hello" in line for line in buf.snapshot())

def test_control_panel_shows_pre_existing_log(qapp):
    from app.panels.control_panel import ControlPanel
    from app.utils import log_buffer as lb
    lb.log_buffer.append("startup line")
    cp = ControlPanel()
    assert "startup line" in cp._log_view.toPlainText()
