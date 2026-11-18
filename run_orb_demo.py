"""Opens only the EVA orb in a window, to check the design on your machine.

Run from the EVA folder:   python run_orb_demo.py
"""
import sys

from PySide6.QtWidgets import QApplication, QMainWindow

from eva.ui.orb import OrbWidget


def main() -> None:
    app = QApplication(sys.argv)
    win = QMainWindow()
    win.setWindowTitle("EVA orb")
    win.setCentralWidget(OrbWidget())
    win.resize(900, 900)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
