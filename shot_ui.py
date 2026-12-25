# -*- coding: utf-8 -*-
"""离屏把体检界面渲染成 PNG，便于验收布局（不影响桌面窗口）。"""
import os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
import health_check as H

app = QApplication([])
w = H.App()
w.resize(880, 760)
w.show()

deadline = time.time() + 60
while time.time() < deadline:
    app.processEvents()
    time.sleep(0.05)
    if w.worker is None:
        continue
    if not w.worker.isRunning() and w.foot.text().startswith("上次体检"):
        break

app.processEvents()
time.sleep(0.3)
app.processEvents()
out = sys.argv[1] if len(sys.argv) > 1 else "ui.png"
w.grab().save(out)
print("saved", out, "foot=", w.foot.text(), "state=", w.state.text())
