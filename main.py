"""船期跟踪台 · 多源货物跟踪 —— 程序入口。

运行:  python main.py
"""
from __future__ import annotations

import signal
import sys

from PySide6.QtWidgets import QApplication

from tracktool import __version__
from tracktool.ui import styles
from tracktool.ui.main_window import MainWindow


def main() -> int:
    # Ctrl+C / 关闭控制台窗口时不走 QWidget.closeEvent,而后台可能仍有查询线程在跑,
    # 对象析构阶段销毁运行中的 QThread 会让 Qt qFatal。用默认信号处理让进程直接结束,
    # 行为可预期(放弃未完成的查询,但不会以崩溃形式退出)。
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    app = QApplication(sys.argv)
    app.setApplicationName("船期跟踪台")
    app.setApplicationVersion(__version__)   # 与 tracktool.__version__ 保持一致

    win = MainWindow()   # 构造时会应用记住的主题(QSettings)
    app.setStyleSheet(styles.QSS)   # 在主题确定后套一次(app 级会传播到子控件与弹窗)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
