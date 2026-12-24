# -*- coding: utf-8 -*-
"""QGIS 3.22+ ve QGIS 4 (Qt6) arasında sürüm farklarını gizleyen yardımcılar."""

from qgis.core import Qgis, QgsField
from qgis.PyQt.QtCore import QVariant

try:  # QGIS 3.38+ ve QGIS 4: alan tipleri QMetaType ile tanımlanır
    from qgis.PyQt.QtCore import QMetaType

    _USE_METATYPE = Qgis.versionInt() >= 33800
except ImportError:  # pragma: no cover - çok eski PyQt
    QMetaType = None
    _USE_METATYPE = False


def make_field(name: str, kind: str) -> QgsField:
    """Sürüme uygun :class:`QgsField` oluşturur.

    :param name: Alan adı
    :param kind: "str", "int" veya "float"
    """
    if _USE_METATYPE:
        types = {
            "str": QMetaType.Type.QString,
            "int": QMetaType.Type.Int,
            "float": QMetaType.Type.Double,
        }
    else:
        types = {"str": QVariant.String, "int": QVariant.Int, "float": QVariant.Double}
    field = QgsField(name, types[kind])
    if kind == "str":
        field.setLength(254)  # Shapefile sınırı: dışa aktarmada uyarı çıkmasın
    return field
