# -*- coding: utf-8 -*-
"""
Veri Köprüsü ana penceresi.

Pencere modsuz (non-modal) açılır; böylece kullanıcı pencere açıkken
haritada obje seçip "Seçili Alanı Gönder" ile yalnızca seçimi dışa aktarabilir.
"""

import os

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsFeedback,
    QgsMapLayerProxyModel,
    QgsProject,
    QgsSettings,
    QgsVectorLayer,
)
from qgis.gui import QgsFileWidget, QgsMapLayerComboBox, QgsProjectionSelectionWidget
from qgis.PyQt import uic
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon, QPixmap
from qgis.PyQt.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QListWidgetItem,
)

from .core.exporter import FORMATS, ExportError, export_layer, with_extension
from .core.i18n import is_turkish, t
from .core.importer import FILE_FILTER, SUPPORTED_EXTENSIONS, import_files

FORM_CLASS, _ = uic.loadUiType(os.path.join(os.path.dirname(__file__), "plugin_dialog_base.ui"))

PLUGIN_TITLE = "Veri Köprüsü"
_SETTINGS_KEY = "veri_koprusu"

_ACCENT = "#1f6feb"
_STYLE = """
QFrame#header {
    border-radius: 10px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0b4f8a, stop:1 #1aa3a3);
}
QLabel#lblTitle { color: white; font-size: 15pt; font-weight: 600; background: transparent; }
QLabel#lblSubtitle { color: rgba(255,255,255,0.85); font-size: 8.5pt; background: transparent; }
QLabel#lblLogo { background: transparent; }
QListWidget#fileList {
    border: 2px dashed rgba(31,111,235,0.55);
    border-radius: 8px;
    background: rgba(31,111,235,0.05);
    padding: 4px;
}
QListWidget#fileList::item { padding: 3px 4px; }
QLabel#lblFormats { color: rgba(127,127,127,0.95); font-size: 8pt; }
QLabel#lblProjectCrs, QLabel#lblSelection {
    border-left: 4px solid #1aa3a3;
    border-radius: 4px;
    background: rgba(26,163,163,0.10);
    padding: 7px 9px;
}
QPushButton#btnImport, QPushButton#btnExportSelected {
    color: white; font-weight: 600; font-size: 10pt;
    border: none; border-radius: 8px; padding: 0 8px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 ACCENT, stop:1 #1aa3a3);
}
QPushButton#btnImport:hover, QPushButton#btnExportSelected:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3b82f6, stop:1 #22b8b8);
}
QPushButton#btnImport:disabled, QPushButton#btnExportSelected:disabled {
    background: rgba(127,127,127,0.35);
}
QPushButton#btnExportAll {
    font-weight: 600; font-size: 10pt;
    border: 2px solid ACCENT; border-radius: 8px; padding: 0 8px;
    color: ACCENT; background: transparent;
}
QPushButton#btnExportAll:hover { background: rgba(31,111,235,0.08); }
QProgressBar#progressBar { border: none; border-radius: 3px; background: rgba(127,127,127,0.18); }
QProgressBar#progressBar::chunk {
    border-radius: 3px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 ACCENT, stop:1 #1aa3a3);
}
QLabel#lblStatus { color: rgba(127,127,127,0.95); font-size: 8pt; }
QLabel#lblSignature { color: rgba(127,127,127,0.95); font-size: 8pt; font-style: italic; padding-right: 3px; }
""".replace("ACCENT", _ACCENT)


def _vector_filter():
    """QgsMapLayerComboBox için 'yalnızca vektör' filtresi (3.22 … 4.x)."""
    if hasattr(Qgis, "LayerFilter"):
        return Qgis.LayerFilter.VectorLayer
    return QgsMapLayerProxyModel.VectorLayer


def _save_mode():
    storage = getattr(QgsFileWidget, "StorageMode", None)
    return storage.SaveFile if storage is not None else QgsFileWidget.SaveFile


def _embed(host, widget):
    """.ui içindeki yer tutucu widget'a QGIS bileşenini yerleştirir."""
    layout = QHBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(widget)


class VeriKoprusuDialog(QDialog, FORM_CLASS):
    """İçe Aktar / Dışa Aktar sekmelerinden oluşan ana pencere."""

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.setupUi(self)
        self._translate_ui()
        self.iface = iface
        self._watched_layer = None
        self._busy = False

        self._build_widgets()
        self._connect_signals()
        self._refresh_project_crs()
        self._on_format_changed()
        self._on_layer_changed(self.layerCombo.currentLayer())

    # ------------------------------------------------------------------ #
    # Kurulum
    # ------------------------------------------------------------------ #
    def _translate_ui(self):
        """.ui içindeki Türkçe metinleri arayüz diline çevirir."""
        for name in ("lblSubtitle", "lblDropHint", "btnAddFiles", "btnRemoveFiles",
                     "btnClearFiles", "btnImport", "lblLayer", "lblFormat", "lblCrs",
                     "lblOutput", "btnExportAll", "btnExportSelected"):
            widget = getattr(self, name)
            widget.setText(t(widget.text()))
        for index in range(self.tabs.count()):
            self.tabs.setTabText(index, t(self.tabs.tabText(index)))

    def _build_widgets(self):
        """QGIS'e özgü bileşenleri oluşturur ve görünümü ayarlar."""
        self.layerCombo = QgsMapLayerComboBox(self)
        self.layerCombo.setFilters(_vector_filter())
        _embed(self.layerHost, self.layerCombo)

        self.crsWidget = QgsProjectionSelectionWidget(self)
        self.crsWidget.setCrs(QgsProject.instance().crs())
        _embed(self.crsHost, self.crsWidget)

        self.outputWidget = QgsFileWidget(self)
        self.outputWidget.setStorageMode(_save_mode())
        self.outputWidget.setDialogTitle(t("Kayıt yeri seçin"))
        _embed(self.outputHost, self.outputWidget)

        for key, fmt in FORMATS.items():
            self.cmbFormat.addItem(fmt.label, key)
        saved = QgsSettings().value(_SETTINGS_KEY + "/format", "gpkg")
        index = self.cmbFormat.findData(saved)
        self.cmbFormat.setCurrentIndex(max(index, 0))

        self._apply_style()

    def _apply_style(self):
        """Başlık şeridi, sürükle-bırak alanı ve vurgulu düğmeler.

        Seçiciler nesne adına (#ad) bağlıdır; QGIS bileşenlerinin kendi görünümü
        bozulmaz. Yarı saydam renkler açık ve koyu temada okunur kalır.
        """
        icon = QPixmap(os.path.join(os.path.dirname(__file__), "icon.png"))
        if not icon.isNull():
            self.lblLogo.setPixmap(icon.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
        self.setWindowIcon(QIcon(icon))
        self.fileList.setMinimumHeight(120)
        self.btnImport.setDefault(True)
        self.btnExportSelected.setDefault(False)
        self.setStyleSheet(_STYLE)

    def _connect_signals(self):
        self.btnAddFiles.clicked.connect(self._choose_files)
        self.btnRemoveFiles.clicked.connect(self._remove_selected_files)
        self.btnClearFiles.clicked.connect(self.fileList.clear)
        self.btnImport.clicked.connect(self._run_import)
        self.btnExportAll.clicked.connect(lambda: self._run_export(selected_only=False))
        self.btnExportSelected.clicked.connect(lambda: self._run_export(selected_only=True))
        self.cmbFormat.currentIndexChanged.connect(self._on_format_changed)
        self.layerCombo.layerChanged.connect(self._on_layer_changed)
        QgsProject.instance().crsChanged.connect(self._refresh_project_crs)

    def cleanup(self):
        """Eklenti kaldırılırken sinyal bağlantılarını çözer."""
        try:
            QgsProject.instance().crsChanged.disconnect(self._refresh_project_crs)
        except (TypeError, RuntimeError):
            pass
        self._watch_layer(None)

    # ------------------------------------------------------------------ #
    # Pencere olayları
    # ------------------------------------------------------------------ #
    def showEvent(self, event):  # noqa: N802 - Qt adlandırması
        """Pencere açılınca aktif katmanı ve proje CRS'sini günceller."""
        super().showEvent(event)
        layer = self.iface.activeLayer()
        if isinstance(layer, QgsVectorLayer):
            self.layerCombo.setLayer(layer)
        self._refresh_project_crs()

    def dragEnterEvent(self, event):  # noqa: N802
        if self._dropped_paths(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802
        self.dragEnterEvent(event)

    def dropEvent(self, event):  # noqa: N802
        paths = self._dropped_paths(event)
        if paths:
            self.tabs.setCurrentWidget(self.tabImport)
            self._add_paths(paths)
            event.acceptProposedAction()

    @staticmethod
    def _dropped_paths(event):
        mime = event.mimeData()
        if not mime.hasUrls():
            return []
        return [url.toLocalFile() for url in mime.urls()
                if url.isLocalFile()
                and os.path.splitext(url.toLocalFile())[1].lower() in SUPPORTED_EXTENSIONS]

    # ------------------------------------------------------------------ #
    # İçe aktarma
    # ------------------------------------------------------------------ #
    def _refresh_project_crs(self):
        crs = QgsProject.instance().crs()
        if crs.isValid():
            text = t("<b>Proje CRS:</b> {} – {}<br>Dosyanın koordinat sistemi otomatik bulunur, "
                     "veri haritada doğru yerine oturur.").format(
                         crs.authid(), crs.description())
        else:
            text = t("<b>Projede CRS tanımlı değil.</b><br>Dosyanın koordinat sistemi otomatik "
                     "bulunur; haritayı verinin bölgesine yaklaştırmanız tespiti kolaylaştırır.")
        self.lblProjectCrs.setText(text)

    def _choose_files(self):
        settings = QgsSettings()
        start = settings.value(_SETTINGS_KEY + "/last_dir", os.path.expanduser("~"))
        paths, _ = QFileDialog.getOpenFileNames(self, t("İçe aktarılacak dosyaları seçin"),
                                                start, FILE_FILTER)
        if paths:
            settings.setValue(_SETTINGS_KEY + "/last_dir", os.path.dirname(paths[0]))
            self._add_paths(paths)

    def _add_paths(self, paths):
        """Listeye dosya ekler (aynı dosya iki kez eklenmez)."""
        existing = {self.fileList.item(i).data(Qt.ItemDataRole.UserRole)
                    for i in range(self.fileList.count())}
        for path in paths:
            path = os.path.normpath(path)
            if path in existing:
                continue
            item = QListWidgetItem(os.path.basename(path))
            item.setToolTip(path)
            item.setData(Qt.ItemDataRole.UserRole, path)
            self.fileList.addItem(item)
            existing.add(path)

    def _canvas_hint(self):
        """Harita penceresinde görünen alan: proje boşken konum ipucu olur."""
        try:
            canvas = self.iface.mapCanvas()
            return canvas.extent(), canvas.mapSettings().destinationCrs()
        except Exception:  # noqa: BLE001
            return None

    def _remove_selected_files(self):
        for item in self.fileList.selectedItems():
            self.fileList.takeItem(self.fileList.row(item))

    def _run_import(self):
        """Listedeki tüm dosyaları projeye ekler."""
        if self._busy:
            return
        paths = [self.fileList.item(i).data(Qt.ItemDataRole.UserRole)
                 for i in range(self.fileList.count())]
        if not paths:
            self.iface.messageBar().pushWarning(PLUGIN_TITLE, t("Önce içe aktarılacak dosya ekleyin."))
            return

        self._set_busy(True)
        try:
            done, failed = import_files(paths, self._report_progress, self._canvas_hint())
        except Exception as exc:  # noqa: BLE001 - beklenmeyen hata pencereyi kilitlemesin
            done, failed = [], [("", str(exc))]
        finally:
            self._set_busy(False)

        bar = self.iface.messageBar()
        if done:
            layers = sum(len(item.layers) for item in done)
            features = sum(item.feature_count for item in done)
            notes = " ".join(sorted({item.crs_note for item in done if item.crs_note}))
            count = "{:,}".format(features)
            if is_turkish():
                count = count.replace(",", ".")
            bar.pushSuccess(PLUGIN_TITLE, t("{} dosya eklendi: {} katman, {} obje. {}").format(
                len(done), layers, count, notes))
            for item in done:
                for warning in item.warnings:
                    bar.pushInfo(PLUGIN_TITLE, "{}: {}".format(item.file_name, warning))
            imported = {os.path.normpath(item.path) for item in done}
            for row in reversed(range(self.fileList.count())):
                if self.fileList.item(row).data(Qt.ItemDataRole.UserRole) in imported:
                    self.fileList.takeItem(row)
            self.lblStatus.setText(t("Son işlem: {} katman eklendi").format(layers))
        for name, error in failed:
            bar.pushWarning(PLUGIN_TITLE, t("{} eklenemedi: {}").format(name or t("Dosya"), error))
        self.iface.mapCanvas().refresh()

    # ------------------------------------------------------------------ #
    # Dışa aktarma
    # ------------------------------------------------------------------ #
    def _on_format_changed(self, *_args):
        """Biçim değişince dosya filtresini, uzantıyı ve CRS kilidini günceller."""
        key = self.cmbFormat.currentData()
        if key not in FORMATS:
            return
        fmt = FORMATS[key]
        QgsSettings().setValue(_SETTINGS_KEY + "/format", key)
        self.outputWidget.setFilter("{} (*{})".format(fmt.label, fmt.extension))
        current = self.outputWidget.filePath()
        if current:
            self.outputWidget.setFilePath(with_extension(current, key))
        if fmt.wgs84_only:
            self.crsWidget.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
            self.crsWidget.setEnabled(False)
            self.crsWidget.setToolTip(t("KML/KMZ her zaman WGS84 (EPSG:4326) kullanır."))
        else:
            if not self.crsWidget.isEnabled():
                self.crsWidget.setCrs(QgsProject.instance().crs())
            self.crsWidget.setEnabled(True)
            self.crsWidget.setToolTip("")

    def _on_layer_changed(self, layer):
        self._watch_layer(layer if isinstance(layer, QgsVectorLayer) else None)
        self._update_selection_label()

    def _watch_layer(self, layer):
        """Seçim sayısını canlı göstermek için katmanın seçim sinyalini dinler."""
        if self._watched_layer is not None:
            try:
                self._watched_layer.selectionChanged.disconnect(self._update_selection_label)
            except (TypeError, RuntimeError):
                pass
        self._watched_layer = layer
        if layer is not None:
            layer.selectionChanged.connect(self._update_selection_label)

    def _update_selection_label(self, *_args):
        layer = self._watched_layer
        try:
            count = layer.selectedFeatureCount() if layer is not None else 0
        except RuntimeError:  # katman silinmiş olabilir
            self._watched_layer = None
            count = 0
        self.lblSelection.setText(t("Haritada seçili obje: <b>{}</b>").format(count))
        self.btnExportSelected.setToolTip(
            t("Haritada seçili {} objeyi dışa aktarır.").format(count) if count
            else t("Önce haritada obje seçin."))

    def _run_export(self, selected_only):
        """Katmanı (veya seçimi) hedef CRS'ye dönüştürerek dosyaya yazar."""
        if self._busy:
            return
        layer = self.layerCombo.currentLayer()
        bar = self.iface.messageBar()
        if not isinstance(layer, QgsVectorLayer):
            bar.pushWarning(PLUGIN_TITLE, t("Lütfen dışa aktarılacak bir vektör katman seçin."))
            return
        if selected_only and layer.selectedFeatureCount() == 0:
            bar.pushWarning(PLUGIN_TITLE, t("'{}' katmanında seçili obje yok. Haritada objeleri "
                                            "seçip tekrar deneyin.").format(layer.name()))
            return

        key = self.cmbFormat.currentData()
        path = self.outputWidget.filePath()
        if not path:
            fmt = FORMATS[key]
            start = os.path.join(QgsSettings().value(_SETTINGS_KEY + "/last_out_dir",
                                                     os.path.expanduser("~")),
                                 layer.name() + fmt.extension)
            path, _ = QFileDialog.getSaveFileName(self, t("Kayıt yeri seçin"), start,
                                                  "{} (*{})".format(fmt.label, fmt.extension))
            if not path:
                return
        path = with_extension(path, key)
        self.outputWidget.setFilePath(path)
        QgsSettings().setValue(_SETTINGS_KEY + "/last_out_dir", os.path.dirname(path))

        feedback = QgsFeedback()
        feedback.progressChanged.connect(lambda value: self.progressBar.setValue(int(value)))
        self._set_busy(True)
        try:
            result = export_layer(layer, path, key, self.crsWidget.crs(), selected_only, feedback)
        except ExportError as exc:
            bar.pushWarning(PLUGIN_TITLE, str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            bar.pushCritical(PLUGIN_TITLE, t("Beklenmeyen hata: {}").format(exc))
            return
        finally:
            self._set_busy(False)

        what = t("seçili obje") if selected_only else t("obje")
        bar.pushSuccess(PLUGIN_TITLE, "{} {} → {} ({}) {}".format(
            result.feature_count, what, os.path.basename(result.path),
            result.crs_authid, result.note).strip())
        self.lblStatus.setText(t("Son işlem: {} kaydedildi").format(os.path.basename(result.path)))

    # ------------------------------------------------------------------ #
    # Ortak
    # ------------------------------------------------------------------ #
    def _report_progress(self, percent, name):
        self.progressBar.setValue(percent)
        self.lblStatus.setText(t("Okunuyor: {}").format(name) if name else "")
        QApplication.processEvents()

    def _set_busy(self, busy):
        """İşlem sırasında düğmeleri kilitler ve bekleme imlecini gösterir."""
        self._busy = busy
        for widget in (self.btnImport, self.btnExportAll, self.btnExportSelected,
                       self.btnAddFiles, self.btnRemoveFiles, self.btnClearFiles):
            widget.setEnabled(not busy)
        if busy:
            self.progressBar.setValue(0)
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        else:
            QApplication.restoreOverrideCursor()
            self.progressBar.setValue(100)
