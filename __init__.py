# -*- coding: utf-8 -*-
"""
Veri Köprüsü - QGIS eklentisi.

NetCAD (.ncz) ve yaygın CBS/CAD dosyalarını projeye ekler; katmanları veya
seçili objeleri istenen koordinat sisteminde dışa aktarır.

Yazar: Bilgehan Çetinkaya
Lisans: GNU GPL v2 veya üstü
"""


def classFactory(iface):  # noqa: N802 - QGIS'in beklediği ad
    """QGIS eklenti giriş noktası."""
    from .main_plugin import VeriKoprusuPlugin

    return VeriKoprusuPlugin(iface)
