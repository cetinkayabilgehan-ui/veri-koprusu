# -*- coding: utf-8 -*-
"""
Kaynak koordinat sistemi tespiti (dünya geneli).

Bir dosyanın koordinatları hangi sistemde çizilmiş? Dosyada CRS yoksa
(NetCAD .ncz, ham .dxf, .prj'siz .shp ...) ya da dosyadaki CRS veriyi
imkânsız bir yere koyuyorsa, sistem verinin *nereye düşmesi gerektiğine*
bakılarak bulunur.

1. Referans bölge
   Verinin düşmesi beklenen yer sırasıyla şuradan alınır:
   projedeki katmanların kapsamı → harita penceresinde görünen alan →
   proje CRS'sinin kullanım alanı (ör. TM30 için 28.5°-31.5° D, Türkiye).
2. Adaylar
   Dosyanın CRS'si, proje CRS'si, (derece görünümlü veride) WGS 84 ve
   PROJ veritabanındaki, kullanım alanı referans bölgeyle kesişen tüm
   EPSG projeksiyonları (UTM, TM, Gauss-Krüger, ulusal ızgaralar ...).
3. Seçim
   * Dosyanın CRS'si veriyi kendi kullanım alanına koyuyorsa ona güvenilir.
   * Değilse veriyi referans bölgeye düşüren adaylar puanlanır:
     kendi kullanım alanı içinde mi → veriyi kapsayan en küçük proje katmanı
     → öncelik (dosya, proje, aynı elipsoit) → daha dar kullanım alanı.
"""

import math
import os
import sqlite3
from typing import List, Optional, Tuple

from .i18n import t

from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)

WGS84_ID = "EPSG:4326"
# Referans bölgenin çevresine eklenen pay (derece, ~20 km)
_NEAR_BUFFER_DEG = 0.2
# Bundan geniş katmanlar/görünümler (altlık haritalar) referans sayılmaz (derece)
_MAX_REFERENCE_SPAN_DEG = 20.0
_WORLD = QgsRectangle(-180.0, -90.0, 180.0, 90.0)

_projected_rows = None  # proj.db önbelleği: [(kod, ad, batı, güney, doğu, kuzey)]


# ---------------------------------------------------------------------- #
# PROJ veritabanı
# ---------------------------------------------------------------------- #
def _proj_db_path() -> Optional[str]:
    """QGIS'in kullandığı proj.db dosyasını bulur."""
    folders = []
    try:
        from qgis.core import QgsProjUtils
    except ImportError:  # eski sürüm
        QgsProjUtils = None
    if QgsProjUtils is not None and hasattr(QgsProjUtils, "searchPaths"):
        folders.extend(QgsProjUtils.searchPaths())
    for key in ("PROJ_DATA", "PROJ_LIB"):
        if os.environ.get(key):
            folders.extend(os.environ[key].split(os.pathsep))
    prefix = QgsApplication.prefixPath()
    folders += [os.path.join(prefix, "share", "proj"),
                os.path.join(prefix, "..", "..", "share", "proj"),
                os.path.join(prefix, "..", "share", "proj"),
                os.path.join(prefix, "Resources", "proj")]
    for folder in folders:
        path = os.path.join(folder, "proj.db")
        if os.path.isfile(path):
            return path
    return None


def _load_projected_rows():
    """Tüm geçerli EPSG projeksiyonlarını kullanım alanlarıyla yükler (bir kez)."""
    global _projected_rows
    if _projected_rows is not None:
        return _projected_rows
    rows = []
    path = _proj_db_path()
    if path:
        query = (
            "SELECT p.code, p.name, e.west_lon, e.south_lat, e.east_lon, e.north_lat "
            "FROM projected_crs p "
            "JOIN usage u ON u.object_table_name = 'projected_crs' "
            " AND u.object_auth_name = p.auth_name AND u.object_code = p.code "
            "JOIN extent e ON e.auth_name = u.extent_auth_name AND e.code = u.extent_code "
            "WHERE p.auth_name = 'EPSG' AND p.deprecated = 0")
        try:
            uri = "file:{}?mode=ro".format(path.replace("\\", "/"))
            with sqlite3.connect(uri, uri=True) as connection:
                rows = [r for r in connection.execute(query)
                        if None not in r[2:]]
        except sqlite3.Error:
            rows = []
    _projected_rows = rows
    return rows


def _fallback_rows():
    """proj.db okunamazsa: WGS 84 UTM dilimleri ve küresel sistemler."""
    rows = [("3857", "WGS 84 / Pseudo-Mercator", -180.0, -85.0, 180.0, 85.0)]
    for zone in range(1, 61):
        west = -180.0 + (zone - 1) * 6
        rows.append((str(32600 + zone), "WGS 84 / UTM {}N".format(zone), west, 0.0, west + 6, 84.0))
        rows.append((str(32700 + zone), "WGS 84 / UTM {}S".format(zone), west, -80.0, west + 6, 0.0))
    return rows


# ---------------------------------------------------------------------- #
# Geometri yardımcıları (derece cinsinden boylam/enlem dikdörtgenleri)
# ---------------------------------------------------------------------- #
def _finite(rect: QgsRectangle) -> bool:
    return not rect.isNull() and all(
        math.isfinite(v) for v in (rect.xMinimum(), rect.yMinimum(),
                                   rect.xMaximum(), rect.yMaximum()))


def _box_parts(west, south, east, north):
    """Antimeridyeni aşan kullanım alanlarını iki parçaya böler."""
    if west <= east:
        return [QgsRectangle(west, south, east, north)]
    return [QgsRectangle(west, south, 180.0, north), QgsRectangle(-180.0, south, east, north)]


def _inside(rect: QgsRectangle, x, y) -> bool:
    return (rect.xMinimum() <= x <= rect.xMaximum()
            and rect.yMinimum() <= y <= rect.yMaximum())


def _contains(parts, x, y, tolerance=0.0) -> bool:
    return any(p.xMinimum() - tolerance <= x <= p.xMaximum() + tolerance
               and p.yMinimum() - tolerance <= y <= p.yMaximum() + tolerance for p in parts)


def _to_wgs84(rect: QgsRectangle, crs, project) -> Optional[QgsRectangle]:
    wgs84 = QgsCoordinateReferenceSystem(WGS84_ID)
    try:
        result = QgsCoordinateTransform(crs, wgs84, project).transformBoundingBox(rect)
    except Exception:  # noqa: BLE001 - dönüşüm alanı dışı vb.
        return None
    if not _finite(result) or not (_inside(_WORLD, result.xMinimum(), result.yMinimum())
                                   and _inside(_WORLD, result.xMaximum(), result.yMaximum())):
        return None
    return result


def _point_to_wgs84(x, y, crs, project):
    try:
        point = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem(WGS84_ID),
                                       project).transform(QgsPointXY(x, y))
    except Exception:  # noqa: BLE001
        return None
    if not (math.isfinite(point.x()) and math.isfinite(point.y())):
        return None
    if not (-180.0 <= point.x() <= 180.0 and -90.0 <= point.y() <= 90.0):
        return None
    return point


def _crs_bounds(crs: QgsCoordinateReferenceSystem):
    """CRS'nin kullanım alanı (derece); bilinmiyorsa None."""
    try:
        bounds = crs.bounds()
    except Exception:  # noqa: BLE001
        return None
    if not _finite(bounds) or bounds.width() <= 0 or bounds.height() <= 0:
        return None
    return [bounds]


# ---------------------------------------------------------------------- #
# Referans bölge
# ---------------------------------------------------------------------- #
def _reference_extents(project: QgsProject, exclude=()) -> List[QgsRectangle]:
    """Projedeki gerçek veri katmanlarının kapsamları (derece)."""
    extents = []
    for layer in project.mapLayers().values():
        if layer.id() in exclude or not layer.isValid() or not layer.crs().isValid():
            continue
        if isinstance(layer, QgsRasterLayer):
            if layer.providerType() != "gdal":
                continue  # WMS/XYZ altlıkları referans değildir
        elif not isinstance(layer, QgsVectorLayer):
            continue
        extent = layer.extent()
        if not _finite(extent):
            continue
        box = _to_wgs84(extent, layer.crs(), project)
        if box is not None and max(box.width(), box.height()) <= _MAX_REFERENCE_SPAN_DEG:
            extents.append(box)
    return extents


def _union(extents: List[QgsRectangle]) -> Optional[QgsRectangle]:
    if not extents:
        return None
    result = QgsRectangle(extents[0])
    for extent in extents[1:]:
        result.combineExtentWith(extent)
    return result


def _reference_area(project, references, hint):
    """(bölge, açıklama) döndürür; bilinmiyorsa (None, '')."""
    area = _union(references)
    if area is not None:
        return area, t("proje katmanları")
    if hint is not None:
        rect, crs = hint
        if crs is not None and crs.isValid() and _finite(rect):
            box = _to_wgs84(rect, crs, project)
            if box is not None and max(box.width(), box.height()) <= _MAX_REFERENCE_SPAN_DEG:
                return box, t("harita görünümü")
    if project.crs().isValid():
        bounds = _crs_bounds(project.crs())
        if bounds and max(bounds[0].width(), bounds[0].height()) <= _MAX_REFERENCE_SPAN_DEG:
            return bounds[0], t("proje CRS'sinin kullanım alanı")
    return None, ""


# ---------------------------------------------------------------------- #
# Ana fonksiyon
# ---------------------------------------------------------------------- #
def detect_source_crs(raw_extent: Optional[QgsRectangle],
                      file_crs: Optional[QgsCoordinateReferenceSystem] = None,
                      project: Optional[QgsProject] = None,
                      exclude_layer_ids=(),
                      hint=None) -> Tuple[Optional[QgsCoordinateReferenceSystem], str]:
    """Verinin ham koordinat kapsamından gerçek kaynak CRS'yi bulur.

    :param raw_extent: Dosyadaki ham koordinatların kapsamı
    :param file_crs: Dosyada tanımlı CRS (yoksa None)
    :param project: Proje (varsayılan: ``QgsProject.instance()``)
    :param exclude_layer_ids: Referans sayılmayacak katman kimlikleri
    :param hint: İsteğe bağlı ``(QgsRectangle, QgsCoordinateReferenceSystem)``:
        harita penceresinde görünen alan
    :returns: (CRS veya None, kullanıcıya gösterilecek açıklama)
    """
    project = project or QgsProject.instance()
    project_crs = project.crs()
    has_file_crs = file_crs is not None and file_crs.isValid()

    if raw_extent is None or not _finite(raw_extent):
        fallback = file_crs if has_file_crs else project_crs
        return (fallback if fallback.isValid() else None), ""

    cx, cy = raw_extent.center().x(), raw_extent.center().y()
    looks_geographic = (-180 <= raw_extent.xMinimum() and raw_extent.xMaximum() <= 180
                        and -90 <= raw_extent.yMinimum() and raw_extent.yMaximum() <= 90)

    # 1) Dosyanın CRS'si veriyi kendi kullanım alanına koyuyorsa ona güven
    if has_file_crs:
        point = _point_to_wgs84(cx, cy, file_crs, project)
        bounds = _crs_bounds(file_crs)
        if point is not None and (bounds is None or _contains(bounds, point.x(), point.y(), 0.5)):
            return file_crs, _note(file_crs, "file")

    references = _reference_extents(project, exclude_layer_ids)
    area, area_source = _reference_area(project, references, hint)

    wgs84 = QgsCoordinateReferenceSystem(WGS84_ID)
    if area is None:
        # Nereye düşmesi gerektiğini bilmiyoruz: en makul tercih
        if project_crs.isValid():
            point = _point_to_wgs84(cx, cy, project_crs, project)
            bounds = _crs_bounds(project_crs)
            if point is not None and (bounds is None or _contains(bounds, point.x(), point.y(), 0.5)):
                return project_crs, _note(project_crs, "project")
        if looks_geographic:
            return wgs84, _note(wgs84, "geographic")
        if project_crs.isValid():
            return project_crs, t("Uyarı: Koordinat sistemi belirlenemedi; proje CRS'si atandı.")
        return None, t("Uyarı: Koordinat sistemi belirlenemedi. Katmana CRS'yi elle atayın.")

    near_area = area.buffered(_NEAR_BUFFER_DEG)
    project_ellipsoid = project_crs.ellipsoidAcronym() if project_crs.isValid() else ""

    # 2) Aday listesi: (crs, etiket, öncelik, kullanım alanı parçaları)
    candidates, seen = [], set()

    def add(crs, label, priority, parts, name=""):
        if crs is None or not crs.isValid():
            return
        key = crs.authid() or crs.toWkt()
        if key in seen:
            return
        seen.add(key)
        # Eksen sırası varyantları ("N-E", "E-N") aynı yeri verir; tanıdık olanı öne al
        variant = 1 if any(tag in name for tag in ("(N-E)", "(E-N)", "(N-W)", "(S-W)", "(W-S)")) else 0
        candidates.append((crs, label, priority, parts, variant))

    if has_file_crs:
        add(file_crs, "file", 0, _crs_bounds(file_crs))
    if project_crs.isValid():
        add(project_crs, "project", 1, _crs_bounds(project_crs))
    if looks_geographic:
        add(wgs84, "geographic", 2, [_WORLD])

    rows = _load_projected_rows() or _fallback_rows()
    for code, name, west, south, east, north in rows:
        if "grid system" in (name or "").lower():
            continue  # dilimsiz ızgara tanımları (ör. "UTM grid system") gerçek CRS değildir
        parts = _box_parts(west, south, east, north)
        if not any(p.intersects(near_area) for p in parts):
            continue
        crs = QgsCoordinateReferenceSystem("EPSG:{}".format(code))
        priority = 3 if (project_ellipsoid and crs.ellipsoidAcronym() == project_ellipsoid) else 4
        add(crs, "guess", priority, parts, name or "")

    # 3) Puanlama
    scored = []
    for crs, label, priority, parts, variant in candidates:
        point = _point_to_wgs84(cx, cy, crs, project)
        if point is None or not _inside(near_area, point.x(), point.y()):
            continue
        own_area = parts is None or _contains(parts, point.x(), point.y(), 0.25)
        smallest = min((r.width() * r.height() for r in references
                        if _inside(r, point.x(), point.y())), default=math.inf)
        usage_size = sum(p.width() * p.height() for p in parts) if parts else math.inf
        scored.append((not own_area, smallest, priority, variant, usage_size, crs, label))

    if not scored:
        if has_file_crs:
            return file_crs, _note(file_crs, "file") + (
                t(" Uyarı: veri {} dışında kaldı.").format(area_source))
        if project_crs.isValid():
            return project_crs, t("Uyarı: Koordinatlar bilinen hiçbir sistemde {} içine "
                                  "düşmedi; proje CRS'si atandı.").format(area_source)
        return None, t("Uyarı: Koordinat sistemi belirlenemedi. Katmana CRS'yi elle atayın.")

    # Proje CRS'si veriyi doğru yere koyuyorsa doğrudan onu kullan
    for item in scored:
        if item[6] == "project" and not item[0]:
            return item[5], _note(item[5], "project")

    scored.sort(key=lambda s: s[:5])
    best = scored[0]
    return best[5], _note(best[5], best[6])


def _note(crs, label) -> str:
    name = "{} ({})".format(crs.description(), crs.authid()) if crs.authid() else crs.description()
    if label == "file":
        return t("Kaynak CRS: {} (dosyadan).").format(name)
    if label == "project":
        return t("Kaynak CRS: {} (proje).").format(name)
    return t("Kaynak CRS otomatik bulundu: {}.").format(name)
