# -*- coding: utf-8 -*-
"""Veri Köprüsü: menü ve araç çubuğu entegrasyonu."""

import os

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QMessageBox

try:  # Qt6 / QGIS 4: QAction QtGui altında
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt5 / QGIS 3
    from qgis.PyQt.QtWidgets import QAction

from .core.i18n import t

MENU_NAME = "&Veri Köprüsü"


class VeriKoprusuPlugin:
    """QGIS'in eklenti yaşam döngüsünü (initGui / unload) yöneten sınıf."""

    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.action = None
        self.dialog = None

    def initGui(self):  # noqa: N802 - QGIS API adı
        """Vektör menüsüne ve araç çubuğuna düğme ekler."""
        icon = QIcon(os.path.join(self.plugin_dir, "icon.png"))
        self.action = QAction(icon, "Veri Köprüsü", self.iface.mainWindow())
        self.action.setObjectName("veriKoprusuAction")
        self.action.setToolTip(t("Veri Köprüsü: CAD ve CBS dosyalarını içe/dışa aktar"))
        self.action.triggered.connect(self.run)
        self.iface.addPluginToVectorMenu(MENU_NAME, self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        """Eklenti kapatılırken eklenen her şeyi kaldırır."""
        if self.action is not None:
            self.iface.removePluginVectorMenu(MENU_NAME, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None
        if self.dialog is not None:
            self.dialog.cleanup()
            self.dialog.close()
            self.dialog.deleteLater()
            self.dialog = None

    def run(self):
        """Pencereyi açar (modsuz: açıkken haritada seçim yapılabilir)."""
        try:
            if self.dialog is None:
                from .plugin_dialog import VeriKoprusuDialog

                self.dialog = VeriKoprusuDialog(self.iface, self.iface.mainWindow())
            self.dialog.show()
            self.dialog.raise_()
            self.dialog.activateWindow()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self.iface.mainWindow(), "Veri Köprüsü",
                                 t("Pencere açılamadı:\n{}").format(exc))
