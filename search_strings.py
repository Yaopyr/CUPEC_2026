"""Search for Python code fragments and UI-related info in PyInstaller exe."""
import re
import sys

EXE_PATH = r"C:\Users\pmeoyx\Desktop\CUPEC_Controller.exe"

with open(EXE_PATH, "rb") as f:
    data = f.read()

# Try to find all readable strings (ASCII + UTF-8)
# Extract all printable ASCII strings of length >= 5
decoded = data.decode('latin-1', errors='ignore')
strings = re.findall(r'[\x20-\x7e]{5,}', decoded)

# Search for window/UI related strings
keywords = [
    'resize', 'setGeometry', 'setFixedSize', 'setMinimumSize',
    'setMaximumSize', 'geometry', 'width', 'height', 'window',
    'QMainWindow', 'QWidget', 'QDialog', 'QApplication',
    'setWindowTitle', 'title', 'PyQt6', 'PySide',
    'addWidget', 'QVBoxLayout', 'QHBoxLayout', 'QGridLayout',
    'QTabWidget', 'QGroupBox', 'QPushButton', 'QLabel',
    'QComboBox', 'QLineEdit', 'QSpinBox', 'QDoubleSpinBox',
    'QTableWidget', 'QTextEdit', 'QPlainTextEdit',
    'showFullScreen', 'showMaximized', 'showNormal',
    'screen', 'display', 'DPI', 'dpi',
    'setStyleSheet', 'font', 'Font',
    'minimumWidth', 'minimumHeight', 'maximumWidth', 'maximumHeight',
    'move(', 'centralWidget',
    'setCentralWidget', 'statusBar', 'menuBar', 'toolBar',
    'serial', 'COM', 'baud', 'port'
]

found_keywords = set()
for s in strings:
    s_lower = s.lower()
    for kw in keywords:
        if kw.lower() in s_lower:
            found_keywords.add(s)

print("=== Found relevant strings ===")
for s in sorted(found_keywords):
    print(f"  {s}")

# Also search for specific patterns using raw bytes
print("\n=== Searching for size patterns ===")
# Look for patterns like '(800, 600)' or 'width=800' etc in bytecode
utf8_str = data.decode('utf-8', errors='ignore')
size_patterns = [
    r'resize\(\d+,\s*\d+\)',
    r'setMinimumSize\(\d+,\s*\d+\)',
    r'setFixedSize\(\d+,\s*\d+\)',
    r'setGeometry\(\d+,\s*\d+,\s*\d+,\s*\d+\)',
    r'addWidget\(.*?\)',
    r'setWindowTitle\([\'"][^\'"]+[\'"]\)',
]

for pat in size_patterns:
    matches = re.findall(pat, utf8_str)
    if matches:
        print(f"  Pattern '{pat}':")
        for m in matches:
            print(f"    {m}")
