# -*- coding: utf-8 -*-
"""
Basit iki dilli metin desteği (Türkçe / İngilizce).

QGIS arayüz dili Türkçe ise metinler olduğu gibi kalır; başka bir dildeyse
İngilizce karşılığı gösterilir. Anahtarlar Türkçe metnin kendisidir; biçim
yer tutucuları ({}) iki dilde de aynı sırada bulunur.
"""

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import QLocale

_EN = {
    # Pencere
    "CAD ve CBS dosyalarını doğru yerine getirin, istediğiniz sistemde gönderin":
        "Bring CAD and GIS files in at the right place, send them out in any CRS",
    "  İçe Aktar  ": "  Import  ",
    "  Dışa Aktar  ": "  Export  ",
    "Dosyaları aşağıdaki alana sürükleyin ya da \"Dosya Ekle\" ile seçin.":
        "Drag files into the area below or pick them with \"Add Files\".",
    "Dosya Ekle…": "Add Files…",
    "Kaldır": "Remove",
    "Temizle": "Clear",
    "Projeye Ekle": "Add to Project",
    "Katman": "Layer",
    "Biçim": "Format",
    "Hedef CRS": "Target CRS",
    "Kayıt yeri": "Save to",
    "Tüm Katmanı Aktar": "Export Layer",
    "Seçili Alanı Gönder": "Send Selection",
    "Kayıt yeri seçin": "Choose where to save",
    "İçe aktarılacak dosyaları seçin": "Choose files to import",
    "<b>Proje CRS:</b> {} – {}<br>Dosyanın koordinat sistemi otomatik bulunur, "
    "veri haritada doğru yerine oturur.":
        "<b>Project CRS:</b> {} – {}<br>The file's coordinate system is detected "
        "automatically and the data lands in the right place.",
    "<b>Projede CRS tanımlı değil.</b><br>Dosyanın koordinat sistemi otomatik bulunur; "
    "haritayı verinin bölgesine yaklaştırmanız tespiti kolaylaştırır.":
        "<b>The project has no CRS.</b><br>The file's coordinate system is detected "
        "automatically; zooming the map to the data's region helps detection.",
    "Önce içe aktarılacak dosya ekleyin.": "Add files to import first.",
    "{} dosya eklendi: {} katman, {} obje. {}": "{} file(s) added: {} layer(s), {} feature(s). {}",
    "Son işlem: {} katman eklendi": "Last action: {} layer(s) added",
    "{} eklenemedi: {}": "Could not add {}: {}",
    "Dosya": "File",
    "KML/KMZ her zaman WGS84 (EPSG:4326) kullanır.": "KML/KMZ always uses WGS 84 (EPSG:4326).",
    "Haritada seçili obje: <b>{}</b>": "Features selected on the map: <b>{}</b>",
    "Haritada seçili {} objeyi dışa aktarır.": "Exports the {} feature(s) selected on the map.",
    "Önce haritada obje seçin.": "Select features on the map first.",
    "Lütfen dışa aktarılacak bir vektör katman seçin.": "Please choose a vector layer to export.",
    "'{}' katmanında seçili obje yok. Haritada objeleri seçip tekrar deneyin.":
        "Layer '{}' has no selected features. Select features on the map and try again.",
    "Beklenmeyen hata: {}": "Unexpected error: {}",
    "seçili obje": "selected feature(s)",
    "obje": "feature(s)",
    "Son işlem: {} kaydedildi": "Last action: {} saved",
    "Okunuyor: {}": "Reading: {}",
    "Pencere açılamadı:\n{}": "The window could not be opened:\n{}",
    "Veri Köprüsü: CAD ve CBS dosyalarını içe/dışa aktar":
        "Veri Köprüsü: import and export CAD/GIS files",
    # İçe aktarma
    "Desteklenen dosyalar": "Supported files",
    "Tüm dosyalar": "All files",
    "Nokta": "Point",
    "Metin": "Text",
    "Çizgi": "Line",
    "Alan": "Polygon",
    "Tablo": "Table",
    "Dosya bulunamadı: {}": "File not found: {}",
    "Desteklenmeyen dosya türü: {}": "Unsupported file type: {}",
    "Dosyada eklenebilecek katman bulunamadı.": "No layer that could be added was found in the file.",
    "{} desteklenmeyen/bozuk NCZ nesnesi atlandı.": "{} unsupported/damaged NCZ object(s) skipped.",
    " Proje CRS'sinde ({}) doğru yerine oturtuldu.": " Placed correctly in the project CRS ({}).",
    "Dosya açılamadı: {}": "The file could not be opened: {}",
    "Dosya boş veya NCZ biçiminde değil.": "The file is empty or not an NCZ file.",
    "NCZ içinde okunabilir geometri bulunamadı.": "No readable geometry was found in the NCZ file.",
    # CRS tespiti
    "proje katmanları": "the project layers",
    "harita görünümü": "the map view",
    "proje CRS'sinin kullanım alanı": "the project CRS area of use",
    "Kaynak CRS: {} (dosyadan).": "Source CRS: {} (from the file).",
    "Kaynak CRS: {} (proje).": "Source CRS: {} (project).",
    "Kaynak CRS otomatik bulundu: {}.": "Source CRS detected automatically: {}.",
    "Uyarı: Koordinat sistemi belirlenemedi; proje CRS'si atandı.":
        "Warning: the coordinate system could not be determined; the project CRS was assigned.",
    "Uyarı: Koordinat sistemi belirlenemedi. Katmana CRS'yi elle atayın.":
        "Warning: the coordinate system could not be determined. Please set the layer CRS manually.",
    " Uyarı: veri {} dışında kaldı.": " Warning: the data lies outside {}.",
    "Uyarı: Koordinatlar bilinen hiçbir sistemde {} içine düşmedi; proje CRS'si atandı.":
        "Warning: in no known system did the coordinates fall within {}; the project CRS was assigned.",
    # Dışa aktarma
    "Lütfen geçerli bir vektör katman seçin.": "Please choose a valid vector layer.",
    "Desteklenmeyen çıktı biçimi: {}": "Unsupported output format: {}",
    "Lütfen kayıt yeri seçin.": "Please choose where to save.",
    "Kayıt klasörü bulunamadı: {}": "Output folder not found: {}",
    "KML/KMZ standardı gereği WGS84 (EPSG:4326) kullanıldı.":
        "WGS 84 (EPSG:4326) was used, as required by the KML/KMZ standard.",
    "Katmanın koordinat sistemi tanımsız; önce katmana CRS atayın.":
        "The layer has no coordinate system; please set its CRS first.",
    "Dosya yazılamadı: {}": "The file could not be written: {}",
    "İşlem iptal edildi.": "The operation was cancelled.",
    "DXF kod sayfası düzeltilemedi: {}": "The DXF code page could not be fixed: {}",
    "KMZ oluşturulamadı: {}": "The KMZ file could not be created: {}",
}

_turkish = None


def is_turkish() -> bool:
    """QGIS arayüz dili Türkçe mi?"""
    global _turkish
    if _turkish is None:
        try:
            locale = QgsApplication.locale()
        except Exception:  # noqa: BLE001
            locale = ""
        if not locale:
            locale = QLocale().name()
        _turkish = (locale or "").lower().startswith("tr")
    return _turkish


def t(text: str) -> str:
    """Metni arayüz diline çevirir (Türkçe değilse İngilizce)."""
    if is_turkish():
        return text
    return _EN.get(text, text)
