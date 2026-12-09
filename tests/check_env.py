import sys

ok = True
try:
    import pymupdf
    print("pymupdf", getattr(pymupdf, "__version__", "?"), "doc:", (pymupdf.__doc__ or "").strip().splitlines()[:1])
except Exception as e:
    ok = False
    print("pymupdf FAIL:", e)

for mod in ("fitz", "ebooklib", "bs4", "lxml", "chardet"):
    try:
        m = __import__(mod)
        print(f"{mod:10s} OK", getattr(m, "VERSION", getattr(m, "__version__", "")))
    except Exception as e:
        print(f"{mod:10s} MISSING ({e.__class__.__name__})")

from PyQt5 import QtCore, QtWidgets
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEnginePage, QWebEngineSettings
print("PyQt5", QtCore.QT_VERSION_STR, "PyQt", QtCore.PYQT_VERSION_STR)
print("QWebEngineView OK")
print("ALL_OK" if ok else "PARTIAL")
