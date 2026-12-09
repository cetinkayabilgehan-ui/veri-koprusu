# -*- coding: utf-8 -*-
"""
Dışa aktarma modülü.

Seçilen katmanı (veya yalnızca seçili objelerini) hedef koordinat sistemine
dönüştürerek (``QgsCoordinateTransform``) GeoPackage, Shapefile, DXF, KML,
KMZ veya GeoJSON olarak yazar. Karakter kodlaması her zaman UTF-8'dir.
"""

import os
import re
import shutil
import tempfile
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional

from .i18n import t
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeedback,
    QgsField,
    QgsProject,
    QgsVectorFileWriter,
    QgsVectorLayer,
)


@dataclass(frozen=True)
class ExportFormat:
    """Bir çıktı biçiminin tanımı."""

    label: str
    driver: str
    extension: str
    wgs84_only: bool = False


#: Desteklenen çıktı biçimleri (anahtar -> tanım)
FORMATS = OrderedDict([
    ("gpkg", ExportFormat("GeoPackage (.gpkg)", "GPKG", ".gpkg")),
    ("shp", ExportFormat("ESRI Shapefile (.shp)", "ESRI Shapefile", ".shp")),
    ("dxf", ExportFormat("AutoCAD DXF (.dxf)", "DXF", ".dxf")),
    ("kml", ExportFormat("Google Earth KML (.kml)", "KML", ".kml", True)),
    ("kmz", ExportFormat("Google Earth KMZ (.kmz)", "KML", ".kmz", True)),
    ("geojson", ExportFormat("GeoJSON (.geojson)", "GeoJSON", ".geojson")),
])

# DXF'te NetCAD/AutoCAD tabakası olarak yazılacak alan adları (öncelik sırasıyla)
_DXF_LAYER_FIELDS = ("tabaka", "layer", "katman", "Layer", "TABAKA", "LAYER")

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")


class ExportError(Exception):
    """Dışa aktarma yapılamadığında kullanıcıya gösterilecek hata."""


@dataclass
class ExportResult:
    """Dışa aktarma sonucu."""

    path: str
    feature_count: int
    crs_authid: str
    note: str = ""


def _writer_enum(member: str):
    """QgsVectorFileWriter enum'larına sürümden bağımsız erişim."""
    for group in ("WriterError", "ActionOnExistingFile"):
        scoped = getattr(QgsVectorFileWriter, group, None)
        if scoped is not None and hasattr(scoped, member):
            return getattr(scoped, member)
    return getattr(QgsVectorFileWriter, member)


_DXF_CODEPAGE = re.compile(rb"(\$DWGCODEPAGE\s*\r?\n\s*3\s*\r?\n)\s*ANSI_\d+")


def fix_dxf_codepage(path: str) -> bool:
    """DXF dosyasını Türkçe kod sayfasına (Windows-1254) dönüştürür.

    GDAL DXF yazıcısı metinleri UTF-8 yazar ama başlığa ``ANSI_1252``
    koyar; bu yüzden ı, ş, ğ, İ gibi harfler NetCAD/AutoCAD'de bozulur.
    Dosya cp1254'e çevrilir ve başlık ``ANSI_1254`` yapılır. cp1254'te
    karşılığı olmayan nadir karakterler ``\\U+XXXX`` olarak yazılır.

    :returns: Dosya değiştirildiyse True
    """
    with open(path, "rb") as handle:
        raw = handle.read()
    if not _DXF_CODEPAGE.search(raw):
        return False
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return False  # zaten tek baytlık bir kod sayfasında
    encoded = bytearray()
    for char in text:
        try:
            encoded += char.encode("cp1254")
        except UnicodeEncodeError:
            encoded += "\\U+{:04X}".format(ord(char)).encode("ascii")
    result = _DXF_CODEPAGE.sub(rb"\1ANSI_1254", bytes(encoded), count=1)
    with open(path, "wb") as handle:
        handle.write(result)
    return True


class _RenameFieldConverter(QgsVectorFileWriter.FieldValueConverter):
    """Bir alanı çıktıda başka adla yazar (DXF'te 'tabaka' -> 'Layer')."""

    def __init__(self, source_name: str, target_name: str):
        super().__init__()
        self.source_name = source_name
        self.target_name = target_name

    def fieldDefinition(self, field):  # noqa: N802 - Qt adlandırması
        renamed = QgsField(field)
        if field.name() == self.source_name:
            renamed.setName(self.target_name)
        return renamed

    def convert(self, field_index, value):  # noqa: D401
        return value

    def clone(self):
        return _RenameFieldConverter(self.source_name, self.target_name)


def with_extension(path: str, format_key: str) -> str:
    """Yolun uzantısını seçilen biçime göre düzeltir."""
    extension = FORMATS[format_key].extension
    root, current = os.path.splitext(path)
    if current.lower() == extension:
        return path
    if current.lower() in {fmt.extension for fmt in FORMATS.values()}:
        return root + extension
    return path + extension


def export_layer(layer: QgsVectorLayer, path: str, format_key: str,
                 target_crs: QgsCoordinateReferenceSystem, selected_only: bool = False,
                 feedback: Optional[QgsFeedback] = None) -> ExportResult:
    """Katmanı dosyaya yazar.

    :param layer: Kaynak vektör katman
    :param path: Çıktı dosya yolu (uzantı otomatik düzeltilir)
    :param format_key: :data:`FORMATS` anahtarı (gpkg, shp, dxf, kml, kmz, geojson)
    :param target_crs: Hedef koordinat sistemi
    :param selected_only: True ise yalnızca seçili objeler yazılır
    :param feedback: İlerleme/iptal için isteğe bağlı ``QgsFeedback``
    :raises ExportError: Kullanıcıya gösterilecek anlaşılır hata
    """
    if layer is None or not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        raise ExportError(t("Lütfen geçerli bir vektör katman seçin."))
    if format_key not in FORMATS:
        raise ExportError(t("Desteklenmeyen çıktı biçimi: {}").format(format_key))
    if not path:
        raise ExportError(t("Lütfen kayıt yeri seçin."))

    selected_count = layer.selectedFeatureCount()
    if selected_only and selected_count == 0:
        raise ExportError(
            t("'{}' katmanında seçili obje yok. Haritada objeleri seçip tekrar deneyin.")
            .format(layer.name()))

    fmt = FORMATS[format_key]
    path = with_extension(path, format_key)
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        raise ExportError(t("Kayıt klasörü bulunamadı: {}").format(folder))

    note = ""
    if target_crs is None or not target_crs.isValid():
        target_crs = layer.crs()
    if fmt.wgs84_only and target_crs != WGS84:
        note = t("KML/KMZ standardı gereği WGS84 (EPSG:4326) kullanıldı.")
        target_crs = WGS84

    source_crs = layer.crs()
    if not source_crs.isValid():
        raise ExportError(t("Katmanın koordinat sistemi tanımsız; önce katmana CRS atayın."))

    if format_key == "kmz":
        _write_kmz(layer, path, target_crs, selected_only, feedback)
    else:
        _write(layer, path, fmt, source_crs, target_crs, selected_only, feedback)

    count = selected_count if selected_only else layer.featureCount()
    return ExportResult(path=path, feature_count=count,
                        crs_authid=target_crs.authid() or target_crs.description(), note=note)


def _write(layer, path, fmt: ExportFormat, source_crs, target_crs, selected_only, feedback):
    """QgsVectorFileWriter ile dönüşümlü yazma."""
    project = QgsProject.instance()
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = fmt.driver
    options.fileEncoding = "UTF-8"
    options.onlySelectedFeatures = selected_only
    options.layerName = layer.name()
    options.actionOnExistingFile = _writer_enum("CreateOrOverwriteFile")
    if feedback is not None:
        options.feedback = feedback
    if source_crs != target_crs:
        options.ct = QgsCoordinateTransform(source_crs, target_crs, project)

    converter = None
    if fmt.driver == "DXF":
        # DXF yalnızca 'Layer' alanını tanır: tabaka adı varsa onu taşı
        names = layer.fields().names()
        layer_field = next((name for name in _DXF_LAYER_FIELDS if name in names), None)
        if layer_field:
            options.attributes = [layer.fields().indexOf(layer_field)]
            converter = _RenameFieldConverter(layer_field, "Layer")
            options.fieldValueConverter = converter
        else:
            options.skipAttributeCreation = True
    elif fmt.driver == "ESRI Shapefile":
        options.layerOptions = ["ENCODING=UTF-8"]

    try:
        result = QgsVectorFileWriter.writeAsVectorFormatV3(
            layer, path, project.transformContext(), options)
    except Exception as exc:  # noqa: BLE001
        raise ExportError(t("Dosya yazılamadı: {}").format(exc)) from exc

    error, message = result[0], result[1]
    if error != _writer_enum("NoError"):
        if feedback is not None and feedback.isCanceled():
            raise ExportError(t("İşlem iptal edildi."))
        raise ExportError(t("Dosya yazılamadı: {}").format(message or error))
    del converter

    if fmt.driver == "DXF":
        try:
            fix_dxf_codepage(path)
        except OSError as exc:
            raise ExportError(t("DXF kod sayfası düzeltilemedi: {}").format(exc)) from exc


def _write_kmz(layer, path, target_crs, selected_only, feedback):
    """Önce geçici KML yazar, sonra KMZ (zip içinde doc.kml) olarak paketler."""
    temp_dir = tempfile.mkdtemp(prefix="veri_koprusu_")
    try:
        kml_path = os.path.join(temp_dir, "doc.kml")
        _write(layer, kml_path, FORMATS["kml"], layer.crs(), target_crs, selected_only, feedback)
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(kml_path, "doc.kml")
        except OSError as exc:
            raise ExportError(t("KMZ oluşturulamadı: {}").format(exc)) from exc
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
