"""Compact local settings dialog for wallet verification and electricity estimates."""
import json
import os
from pathlib import Path
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QLineEdit,
    QDoubleSpinBox, QDialogButtonBox, QLabel, QMessageBox)


CONFIG_PATH=Path.home()/".config/megatron-xmr2/config.json"


class SettingsDialog(QDialog):
    def __init__(self,config,parent=None):
        super().__init__(parent)
        self.setWindowTitle("MEGATRON XMR 2.0  /  SETTINGS")
        self.setMinimumWidth(510)
        self.setModal(True)
        self.config=config
        self.setStyleSheet("""
            QDialog {background:#07172c;color:#e6f8ff;}
            QLabel {color:#b5dcef;font-size:13px;}
            QLineEdit,QDoubleSpinBox {background:#0b2541;color:#dff9ff;border:1px solid #2c9ec5;
                border-radius:6px;padding:8px;min-height:24px;}
            QPushButton {background:#143f62;color:#baf6ff;border:1px solid #39b9e3;
                border-radius:7px;padding:9px;font-weight:bold;}
        """)
        root=QVBoxLayout(self)
        title=QLabel("◈  WALLET & ELECTRICITY")
        title.setStyleSheet("color:#ffad54;font-size:19px;font-weight:bold;")
        root.addWidget(title)
        root.addWidget(QLabel("Local settings only. Your mining services are not modified."))
        form=QFormLayout()
        wallet=config.get("wallet_rpc") or {}
        power=config.get("electricity") or {}
        self.address=QLineEdit(str(wallet.get("address","")))
        self.address.setPlaceholderText("Monero account-0 primary wallet address")
        form.addRow("Wallet address",self.address)
        self.username=QLineEdit(str(wallet.get("username","")))
        self.username.setPlaceholderText("Wallet RPC username")
        form.addRow("Wallet RPC user",self.username)
        self.password=QLineEdit(str(wallet.get("password","")))
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("Local wallet RPC password")
        form.addRow("Wallet RPC password",self.password)
        self.rate=QDoubleSpinBox()
        self.rate.setRange(0,10)
        self.rate.setDecimals(5)
        self.rate.setSingleStep(.01)
        self.rate.setSuffix(" USD/kWh")
        self.rate.setValue(float(power.get("rate_usd_kwh",0.1174)))
        form.addRow("Electricity rate",self.rate)
        self.watts=QDoubleSpinBox()
        self.watts.setRange(0,10000)
        self.watts.setDecimals(1)
        self.watts.setSingleStep(10)
        self.watts.setSuffix(" W")
        self.watts.setValue(float(power.get("farm_watts",0)))
        form.addRow("Farm power draw",self.watts)
        root.addLayout(form)
        hint=QLabel("Power cost uses your manually entered whole-farm watts.\n"
                    "0 W means unknown, not free electricity.\n"
                    "Wallet alarm requires authenticated RPC at 127.0.0.1:18083.")
        hint.setWordWrap(True)
        root.addWidget(hint)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def save(self):
        address=self.address.text().strip()
        if address and (len(address) not in (95,106) or address[0] not in "48"):
            QMessageBox.warning(self,"Invalid wallet","Enter a valid-length Monero primary or subaddress.")
            return
        new=dict(self.config)
        new["wallet_rpc"]={"address":address,"username":self.username.text().strip(),
                           "password":self.password.text()}
        new["electricity"]={"rate_usd_kwh":self.rate.value(),"farm_watts":self.watts.value()}
        try:
            CONFIG_PATH.parent.mkdir(parents=True,exist_ok=True)
            tmp=CONFIG_PATH.with_suffix(".tmp")
            with open(tmp,"w",encoding="utf-8") as stream:
                json.dump(new,stream,indent=2)
                stream.write("\n")
            os.chmod(tmp,0o600)
            os.replace(tmp,CONFIG_PATH)
        except OSError as exc:
            QMessageBox.critical(self,"Save failed",str(exc))
            return
        self.config=new
        self.accept()
