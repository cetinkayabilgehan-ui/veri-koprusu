# -*- coding: utf-8 -*-
"""
İçe aktarma modülü.

* NetCAD .ncz: önce GDAL/OGR denenir; açılamazsa yerleşik saf Python okuyucu
  (:mod:`ncz_parser`) ile bellek katmanlarına (memory layer) aktarılır.
* Diğer biçimler (.shp, .dxf, .kml, .kmz, .gpkg, .geojson, .tab): GDAL/OGR ile
  açılır; çoklu geometri/alt katman içeren dosyalar geometri tipine göre
  ayrılır.

Koordinat sistemi kuralı (kullanıcıya hiçbir şey sorulmaz):
  - Koordinatların hangi sistemde olduğu :mod:`crs_detect` ile bulunur
    (dosyada CRS olsun ya da olmasın, dünyanın her yerinde): dosyanın CRS'si,
    proje CRS'si ve bölgede kullanılan tüm EPSG projeksiyonları denenir;
    veriyi projedeki mevcut katmanların bulunduğu yere oturtan seçilir.
  - NCZ verisi doğrudan proje CRS'sine dönüştürülerek bellek katmanına yazılır.
  - Diğer dosyalara (dosya değiştirilmez) tespit edilen CRS atanır; QGIS
    anlık dönüşümle veriyi proje CRS'sinde doğru yerde gösterir.
"""

import math
import os
import re
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from .i18n import t
from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsFeature,
    QgsFillSymbol,
    QgsGeometry,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsMessageLog,
    QgsNullSymbolRenderer,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsProject,
    QgsProperty,
    QgsProviderRegistry,
    QgsRectangle,
    QgsRendererCategory,
    QgsSymbolLayer,
    QgsTextFormat,
    QgsUnitTypes,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
    QgsWkbTypes,
)
from qgis.PyQt.QtGui import QColor

from .compat import make_field
from .crs_detect import detect_source_crs
from .ncz_parser import NczParseError, NczParser

#: İçe aktarılabilen dosya uzantıları
SUPPORTED_EXTENSIONS = (".ncz", ".shp", ".dxf", ".kml", ".kmz", ".gpkg",
                        ".geojson", ".json", ".tab")

#: Dosya seçme penceresi filtresi
FILE_FILTER = (
    t("Desteklenen dosyalar")
    + " (*.ncz *.NCZ *.shp *.dxf *.kml *.kmz *.gpkg *.geojson *.json *.tab);;"
    "NetCAD (*.ncz *.NCZ);;ESRI Shapefile (*.shp);;AutoCAD DXF (*.dxf);;"
    "KML / KMZ (*.kml *.kmz);;GeoPackage (*.gpkg);;GeoJSON (*.geojson *.json);;"
    "MapInfo TAB (*.tab);;" + t("Tüm dosyalar") + " (*.*)"
)

# Katman paneli grup adları (geometri ailesi)
FAMILY_POINT = t("Nokta")
FAMILY_TEXT = t("Metin")
FAMILY_LINE = t("Çizgi")
FAMILY_POLYGON = t("Alan")
FAMILY_TABLE = t("Tablo")

_FAMILY_ORDER = (FAMILY_POINT, FAMILY_TEXT, FAMILY_LINE, FAMILY_POLYGON, FAMILY_TABLE)

# NCZ nesne türü -> (geometri ailesi, bellek katmanı geometri tipi)
_NCZ_FAMILY = {
    "Point": FAMILY_POINT, "Symbol": FAMILY_POINT, "Block": FAMILY_POINT,
    "Text": FAMILY_TEXT,
    "Line": FAMILY_LINE, "Polyline": FAMILY_LINE, "Arc": FAMILY_LINE,
    "Polygon": FAMILY_POLYGON, "Box": FAMILY_POLYGON, "Circle": FAMILY_POLYGON,
    "Triangle": FAMILY_POLYGON, "MapSheet": FAMILY_POLYGON, "SmartObject": FAMILY_POLYGON,
}
_FAMILY_WKB = {FAMILY_POINT: "Point", FAMILY_TEXT: "Point",
               FAMILY_LINE: "LineString", FAMILY_POLYGON: "Polygon"}


@dataclass
class ImportSummary:
    """Tek bir dosyanın içe aktarma sonucu."""

    path: str
    layers: List[QgsVectorLayer] = field(default_factory=list)
    feature_count: int = 0
    crs_note: str = ""
    warnings: List[str] = field(default_factory=list)

    @property
    def file_name(self) -> str:
        return os.path.basename(self.path)


# ---------------------------------------------------------------------- #
# Sürüm uyumluluğu yardımcıları (QGIS 3.22 ... 4.x)
# ---------------------------------------------------------------------- #
def _enum(owner, scoped: str, member: str, legacy: Optional[str] = None):
    """Önce kapsamlı (scoped) enum'u, yoksa eski düz adı döndürür."""
    group = getattr(owner, scoped, None)
    if group is not None and hasattr(group, member):
        return getattr(group, member)
    return getattr(owner, legacy or member)


def _map_units():
    if hasattr(Qgis, "RenderUnit"):
        return Qgis.RenderUnit.MapUnits
    return QgsUnitTypes.RenderMapUnits


def _layer_options() -> QgsVectorLayer.LayerOptions:
    """CRS sorma penceresini engelleyen katman seçenekleri."""
    options = QgsVectorLayer.LayerOptions(QgsProject.instance().transformContext())
    options.skipCrsValidation = True
    return options


def clean_name(value: str) -> str:
    """Katman paneli için okunabilir, sade bir ad üretir."""
    text = re.sub(r"[\\/:*?\"<>|]+", "_", str(value)).strip(" _")
    return text or "katman"


def family_of_layer(layer: QgsVectorLayer) -> Optional[str]:
    """Katmanın geometri ailesini (Nokta/Çizgi/Alan/Tablo) döndürür.

    Karışık (Unknown/GeometryCollection) katmanlarda None döner.
    """
    text = QgsWkbTypes.displayString(layer.wkbType())
    if text.startswith("NoGeometry"):
        return FAMILY_TABLE
    if "Collection" in text or text.startswith("Unknown"):
        return None
    if "Polygon" in text or "Surface" in text:
        return FAMILY_POLYGON
    if "Line" in text or "Curve" in text:
        return FAMILY_LINE
    if "Point" in text:
        return FAMILY_POINT
    return None


class Importer:
    """Dosyaları QGIS projesine ekleyen sınıf.

    :param project: Hedef proje (varsayılan: ``QgsProject.instance()``)
    :param hint: İsteğe bağlı ``(QgsRectangle, QgsCoordinateReferenceSystem)``;
        harita penceresinde görünen alan (proje boşken konum ipucu olarak kullanılır)
    """

    def __init__(self, project: Optional[QgsProject] = None, hint=None):
        self.project = project or QgsProject.instance()
        self.hint = hint

    # ------------------------------------------------------------------ #
    # Genel giriş noktası
    # ------------------------------------------------------------------ #
    def import_file(self, path: str, add_to_project: bool = True) -> ImportSummary:
        """Tek bir dosyayı okuyup projeye ekler.

        :param path: Dosya yolu
        :param add_to_project: False ise katmanlar yalnızca oluşturulur (test için)
        :raises ValueError: Uzantı desteklenmiyorsa
        :raises RuntimeError: Dosya okunamazsa
        """
        if not os.path.isfile(path):
            raise RuntimeError(t("Dosya bulunamadı: {}").format(path))
        extension = os.path.splitext(path)[1].lower()
        if extension not in SUPPORTED_EXTENSIONS:
            raise ValueError(t("Desteklenmeyen dosya türü: {}").format(extension))

        summary = ImportSummary(path=path)
        if extension == ".ncz":
            self._import_ncz(path, summary)
        else:
            self._import_ogr(path, summary)

        if not summary.layers:
            raise RuntimeError(t("Dosyada eklenebilecek katman bulunamadı."))

        summary.feature_count = sum(max(layer.featureCount(), 0) for layer in summary.layers)
        if add_to_project:
            self._add_to_tree(summary)
        return summary

    # ------------------------------------------------------------------ #
    # CRS kuralı
    # ------------------------------------------------------------------ #
    def _resolve_crs(self, raw_extent: Optional[QgsRectangle],
                     file_crs: Optional[QgsCoordinateReferenceSystem]):
        """Verinin gerçek kaynak CRS'sini ve kullanıcıya gösterilecek notu döndürür."""
        crs, note = detect_source_crs(raw_extent, file_crs, self.project, hint=self.hint)
        if crs is None:
            return QgsCoordinateReferenceSystem(), note
        project_crs = self.project.crs()
        if project_crs.isValid() and crs != project_crs:
            note += t(" Proje CRS'sinde ({}) doğru yerine oturtuldu.").format(
                project_crs.authid() or project_crs.description())
        return crs, note

    # ------------------------------------------------------------------ #
    # GDAL/OGR ile okunan biçimler
    # ------------------------------------------------------------------ #
    def _import_ogr(self, path: str, summary: ImportSummary):
        """OGR ile alt katmanları bulur, geometri tipine göre ayırır."""
        layers = []
        for uri, name in self._ogr_sublayers(path):
            layers.extend(self._open_ogr_split(uri, name))

        if not layers and path.lower().endswith(".kmz"):
            # LIBKML sürücüsü yoksa KMZ içindeki doc.kml doğrudan okunur
            for uri, name in self._ogr_sublayers("/vsizip/{}/doc.kml".format(path)):
                layers.extend(self._open_ogr_split(uri, name))

        if not layers:
            layers = self._open_ogr_split(path, os.path.splitext(os.path.basename(path))[0])

        if not layers:
            return
        # Tüm alt katmanlar aynı dosyadan: kaynak CRS tek seferde, ortak kapsamla bulunur
        raw_extent = None
        for layer in layers:
            extent = layer.extent()
            if extent.isNull():
                continue
            if raw_extent is None:
                raw_extent = QgsRectangle(extent)
            else:
                raw_extent.combineExtentWith(extent)
        file_crs = next((layer.crs() for layer in layers if layer.crs().isValid()), None)
        crs, note = self._resolve_crs(raw_extent, file_crs)
        if crs.isValid():
            for layer in layers:
                layer.setCrs(crs)
        summary.layers.extend(layers)
        summary.crs_note = note

    @staticmethod
    def _ogr_sublayers(path: str):
        """(uri, ad) çiftlerini döndürür; geometri tipleri mümkünse ayrılmış olur."""
        result = []
        try:
            flags = Qgis.SublayerQueryFlag.ResolveGeometryType
            details = QgsProviderRegistry.instance().querySublayers(path, flags)
        except Exception:  # noqa: BLE001 - eski sürüm veya sürücü hatası
            details = []
        for item in details:
            if item.providerKey() != "ogr":
                continue
            result.append((item.uri(), item.name() or os.path.basename(path)))
        return result

    def _open_ogr_split(self, uri: str, name: str) -> List[QgsVectorLayer]:
        """OGR katmanını açar; karışık geometriliyse Nokta/Çizgi/Alan diye böler."""
        base = os.path.splitext(os.path.basename(uri.split("|")[0]))[0]
        display = base if name in ("entities", "", base) else "{} - {}".format(base, name)

        layer = QgsVectorLayer(uri, clean_name(display), "ogr", _layer_options())
        if not layer.isValid():
            return []
        family = family_of_layer(layer)
        if family is not None:
            if family != FAMILY_TABLE and layer.featureCount() == 0:
                return []
            layer.setName(clean_name("{} ({})".format(display, family)))
            return [layer]

        # Karışık geometri: her tip için ayrı katman
        parts = []
        clean_uri = re.sub(r"\|geometrytype=[^|]*", "", uri)
        for geometry, label in (("Point", FAMILY_POINT), ("LineString", FAMILY_LINE),
                                ("Polygon", FAMILY_POLYGON)):
            part = QgsVectorLayer("{}|geometrytype={}".format(clean_uri, geometry),
                                  clean_name("{} ({})".format(display, label)), "ogr",
                                  _layer_options())
            if part.isValid() and part.featureCount() > 0:
                parts.append(part)
        return parts

    # ------------------------------------------------------------------ #
    # NetCAD NCZ
    # ------------------------------------------------------------------ #
    def _import_ncz(self, path: str, summary: ImportSummary):
        """NCZ dosyasını önce GDAL ile, olmazsa yerleşik okuyucuyla aktarır."""
        try:
            probe = QgsVectorLayer(path, "ncz", "ogr", _layer_options())
            gdal_ok = probe.isValid() and probe.featureCount() > 0
        except Exception:  # noqa: BLE001
            gdal_ok = False
        if gdal_ok:
            self._import_ogr(path, summary)
            return

        try:
            document = NczParser(path).parse()
        except NczParseError as exc:
            raise RuntimeError(str(exc)) from exc

        file_crs = None
        if document.epsg:
            candidate = QgsCoordinateReferenceSystem("EPSG:{}".format(document.epsg))
            if candidate.isValid():
                file_crs = candidate
        points = [c for entity in document.entities for c in entity.coords
                  if math.isfinite(c[0]) and math.isfinite(c[1])]
        raw_extent = None
        if points:
            raw_extent = QgsRectangle(min(p[0] for p in points), min(p[1] for p in points),
                                      max(p[0] for p in points), max(p[1] for p in points))
        source_crs, note = self._resolve_crs(raw_extent, file_crs)
        summary.crs_note = note

        # NCZ verisi doğrudan proje CRS'sine dönüştürülür
        project_crs = self.project.crs()
        transform = None
        crs = source_crs
        if source_crs.isValid() and project_crs.isValid() and source_crs != project_crs:
            transform = QgsCoordinateTransform(source_crs, project_crs, self.project)
            crs = project_crs

        stem = os.path.splitext(os.path.basename(path))[0]
        buckets = OrderedDict((family, []) for family in _FAMILY_ORDER)
        for entity in document.entities:
            family = _NCZ_FAMILY.get(entity.kind)
            if family:
                buckets[family].append(entity)

        for family, entities in buckets.items():
            if not entities:
                continue
            layer = self._ncz_layer("{} ({})".format(stem, family), family, entities, crs,
                                    transform)
            if layer is not None and layer.featureCount() > 0:
                summary.layers.append(layer)

        if document.unsupported:
            skipped = sum(document.unsupported.values())
            summary.warnings.append(t("{} desteklenmeyen/bozuk NCZ nesnesi atlandı.").format(skipped))

    def _ncz_layer(self, name: str, family: str, entities, crs,
                   transform: Optional[QgsCoordinateTransform] = None) -> Optional[QgsVectorLayer]:
        """Bir geometri ailesindeki NCZ nesnelerinden bellek katmanı üretir.

        ``transform`` verilirse geometriler kaynak CRS'den ``crs``'ye dönüştürülür.
        """
        uri = _FAMILY_WKB[family]
        if crs.isValid() and crs.authid():
            uri += "?crs={}".format(crs.authid())
        layer = QgsVectorLayer(uri, clean_name(name), "memory", _layer_options())
        if not layer.isValid():
            return None
        # CRS bulunamadıysa bellek katmanının varsayılan WGS 84'ü kalmasın
        layer.setCrs(crs if crs.isValid() else QgsCoordinateReferenceSystem())

        provider = layer.dataProvider()
        provider.addAttributes([
            make_field("tabaka", "str"), make_field("nesne_tipi", "str"),
            make_field("ad", "str"), make_field("metin", "str"),
            make_field("yukseklik", "float"), make_field("aci", "float"),
            make_field("yaricap", "float"), make_field("z", "float"),
            make_field("renk", "str"),
        ])
        layer.updateFields()

        features = []
        for entity in entities:
            geometry = _ncz_geometry(entity, family)
            if geometry is None or geometry.isEmpty():
                continue
            if transform is not None:
                try:
                    geometry.transform(transform)
                except QgsCsException:
                    # dönüşüm alanı dışındaki nesne atlanır
                    continue
            feature = QgsFeature(layer.fields())
            feature.setGeometry(geometry)
            color = entity.color or (0, 0, 0)
            feature.setAttributes([
                entity.layer_name, entity.kind, entity.name, entity.text,
                round(entity.height, 3), round(entity.rotation, 3),
                round(entity.radius, 3), round(entity.coords[0][2], 3) if entity.coords else 0.0,
                "#{:02x}{:02x}{:02x}".format(*color),
            ])
            features.append(feature)
        provider.addFeatures(features)
        layer.updateExtents()

        try:
            _style_ncz_layer(layer, family, entities)
        except Exception as exc:  # noqa: BLE001 - stil hatası veriyi engellemesin
            QgsMessageLog.logMessage(
                "NCZ style could not be applied: {}".format(exc),
                "Veri Köprüsü", Qgis.Warning)
        return layer

    # ------------------------------------------------------------------ #
    # Katman paneli
    # ------------------------------------------------------------------ #
    def _add_to_tree(self, summary: ImportSummary):
        """Katmanları dosya adıyla oluşturulan grubun altına ekler."""
        root = self.project.layerTreeRoot()
        if len(summary.layers) == 1:
            self.project.addMapLayer(summary.layers[0], False)
            root.insertLayer(0, summary.layers[0])
            return
        group = root.insertGroup(0, clean_name(os.path.splitext(summary.file_name)[0]))
        for layer in summary.layers:
            self.project.addMapLayer(layer, False)
            group.addLayer(layer)


# ---------------------------------------------------------------------- #
# NCZ geometri ve stil yardımcıları
# ---------------------------------------------------------------------- #
def _ncz_geometry(entity, family: str) -> Optional[QgsGeometry]:
    """NCZ nesnesini QGIS geometrisine çevirir (yay/daire parçalı yaklaşık)."""
    coords = entity.coords
    if not coords:
        return None
    if family in (FAMILY_POINT, FAMILY_TEXT):
        return QgsGeometry.fromPointXY(QgsPointXY(coords[0][0], coords[0][1]))

    if entity.kind == "Circle":
        ring = _arc_points(coords[0], entity.radius, 0.0, 2 * math.pi, 72)
        return QgsGeometry.fromPolygonXY([ring + [ring[0]]]) if ring else None
    if entity.kind == "Arc":
        start, end = entity.start_angle, entity.end_angle
        if not (math.isfinite(start) and math.isfinite(end)):
            return None
        sweep = (end - start) % (2 * math.pi) or 2 * math.pi
        steps = max(8, int(48 * sweep / (2 * math.pi)))
        points = _arc_points(coords[0], entity.radius, start, sweep, steps, closed=False)
        return QgsGeometry.fromPolylineXY(points) if len(points) >= 2 else None

    points = [QgsPointXY(x, y) for x, y, _ in coords]
    if family == FAMILY_LINE:
        return QgsGeometry.fromPolylineXY(points) if len(points) >= 2 else None
    if len(points) < 3:
        return None
    if points[0] != points[-1]:
        points.append(QgsPointXY(points[0]))
    return QgsGeometry.fromPolygonXY([points])


def _arc_points(center, radius, start, sweep, steps, closed=True):
    """Merkez/yarıçap/açıdan nokta dizisi üretir (açı: doğudan, saat tersine, radyan)."""
    if not (math.isfinite(radius) and radius > 0):
        return []
    count = steps if closed else steps + 1
    return [QgsPointXY(center[0] + radius * math.cos(start + sweep * i / steps),
                       center[1] + radius * math.sin(start + sweep * i / steps))
            for i in range(count)]


def _style_ncz_layer(layer: QgsVectorLayer, family: str, entities):
    """NetCAD tabakalarına göre kategorili stil ve renk uygular.

    Lejantta her NetCAD tabakası ayrı bir kategori olarak görünür; böylece
    tabakalar tek tıkla açılıp kapatılabilir. Çizim rengi her nesnenin
    ``renk`` alanından okunur (NetCAD'deki nesne rengiyle aynı).
    """
    if family == FAMILY_TEXT:
        layer.setRenderer(QgsNullSymbolRenderer())
        _apply_text_labels(layer)
        return

    color_by_layer = {}
    usage = Counter((e.layer_name, e.color or (0, 0, 0)) for e in entities)
    for (name, rgb), _count in usage.most_common():  # tabakanın en sık rengi
        color_by_layer.setdefault(name, rgb)

    categories = []
    for name in sorted(color_by_layer, key=str.lower):
        symbol = _base_symbol(family, QColor(*color_by_layer[name]))
        categories.append(QgsRendererCategory(name, symbol, name))
    layer.setRenderer(QgsCategorizedSymbolRenderer("tabaka", categories))


def _base_symbol(family: str, color: QColor):
    """Aile tipine göre veri tanımlı renkli (``renk`` alanı) sembol üretir."""
    hex_color = color.name()
    color_field = QgsProperty.fromField("renk")
    if family == FAMILY_POINT:
        symbol = QgsMarkerSymbol.createSimple({"name": "circle", "color": hex_color,
                                               "size": "1.6", "outline_style": "no"})
        key = _enum(QgsSymbolLayer, "Property", "FillColor", "PropertyFillColor")
    elif family == FAMILY_LINE:
        symbol = QgsLineSymbol.createSimple({"color": hex_color, "width": "0.3"})
        key = _enum(QgsSymbolLayer, "Property", "StrokeColor", "PropertyStrokeColor")
    else:
        symbol = QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": hex_color,
                                             "outline_width": "0.35"})
        key = _enum(QgsSymbolLayer, "Property", "StrokeColor", "PropertyStrokeColor")
    symbol.symbolLayer(0).setDataDefinedProperty(key, color_field)
    return symbol


def _apply_text_labels(layer: QgsVectorLayer):
    """NetCAD yazılarını gerçek yükseklik ve açılarıyla etiket olarak gösterir."""
    settings = QgsPalLayerSettings()
    settings.fieldName = "metin"
    settings.placement = _enum(Qgis, "LabelPlacement", "OverPoint")
    try:
        settings.quadOffset = _enum(Qgis, "LabelQuadrantPosition", "AboveRight",
                                    "QuadrantAboveRight")
    except AttributeError:
        settings.quadOffset = QgsPalLayerSettings.QuadrantAboveRight

    text_format = QgsTextFormat()
    text_format.setSize(2.0)
    text_format.setSizeUnit(_map_units())
    settings.setFormat(text_format)

    properties = settings.dataDefinedProperties()
    properties.setProperty(_enum(QgsPalLayerSettings, "Property", "Size"),
                           QgsProperty.fromField("yukseklik"))
    properties.setProperty(_enum(QgsPalLayerSettings, "Property", "LabelRotation"),
                           QgsProperty.fromExpression('360 - "aci"'))
    properties.setProperty(_enum(QgsPalLayerSettings, "Property", "Color"),
                           QgsProperty.fromField("renk"))
    settings.setDataDefinedProperties(properties)

    # NetCAD'deki gibi tüm yazılar görünsün (çakışsa bile)
    try:
        settings.placementSettings().setOverlapHandling(Qgis.LabelOverlapHandling.AllowOverlapAlways)
    except AttributeError:
        settings.displayAll = True

    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)


def import_files(paths: List[str],
                 progress: Optional[Callable[[int, str], None]] = None,
                 hint=None):
    """Birden fazla dosyayı sırayla içe aktarır; her birinin CRS'si otomatik bulunur.

    :param paths: Dosya yolları
    :param progress: ``progress(yuzde, dosya_adi)`` geri çağırma fonksiyonu
    :param hint: Harita görünümü ipucu, bkz. :class:`Importer`
    :returns: (başarılı özetler listesi, [(dosya, hata mesajı)] listesi)
    """
    importer = Importer(hint=hint)
    done, failed = [], []
    for index, path in enumerate(paths):
        if progress:
            progress(int(index * 100 / max(len(paths), 1)), os.path.basename(path))
        try:
            done.append(importer.import_file(path))
        except Exception as exc:  # noqa: BLE001 - bir dosya diğerlerini durdurmasın
            failed.append((os.path.basename(path), str(exc)))
    if progress:
        progress(100, "")
    return done, failed
