#!/usr/bin/env python3
"""Megatron XMR 2.0, separate from the production 0.9.x miner dashboard."""
import sys
from PySide6.QtWidgets import QApplication, QMessageBox
from megatron_xmr2.ui import CommandDeck


def main():
    app=QApplication(sys.argv)
    app.setApplicationName("Megatron XMR 2.0")
    try:
        window=CommandDeck()
    except Exception as exc:
        QMessageBox.critical(None,"Megatron XMR 2.0 startup error",str(exc))
        raise
    window.show()
    sys.exit(app.exec())


if __name__=="__main__":
    main()
