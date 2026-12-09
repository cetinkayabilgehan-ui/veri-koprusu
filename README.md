# Veri Köprüsü

**Dosyayı bırakın, haritada doğru yerine otursun.**

Veri Köprüsü, CAD ve CBS dosyalarını tek pencereden QGIS'e getirir ve istediğiniz koordinat sisteminde geri gönderir. Koordinat sistemini bilmeniz ya da seçmeniz gerekmez.

*Drop a file and it lands in the right place. Veri Köprüsü ("Data Bridge") brings CAD/GIS files into QGIS and sends them back out in any coordinate system — without you ever having to pick one.*

- Uyumluluk: QGIS 3.22 ve üstü, QGIS 4 (Qt6)
- Yazar: Bilgehan Çetinkaya
- Lisans: GNU GPL v2 veya üstü

## Kurulum

*Eklentiler → Eklentileri Yönet ve Kur* menüsünde **Veri Köprüsü**'nü arayıp kurun. (ZIP'ten kurmak için: *ZIP dosyasından kur* → `veri_koprusu.zip`.)

Araç çubuğundaki köprü simgesine ya da *Vektör → Veri Köprüsü* menüsüne tıklayın.

## İçe Aktar

1. Dosyaları pencereye sürükleyin ya da **Dosya Ekle…** ile seçin.
2. **Projeye Ekle**'ye basın.

Desteklenen dosyalar: NetCAD `.ncz`, `.dxf`, `.shp`, `.kml`, `.kmz`, `.gpkg`, `.geojson`, MapInfo `.tab`.

### Koordinat sistemi kendiliğinden bulunur

Veri Köprüsü, dosyanın koordinatlarının hangi sistemde çizildiğini kendisi bulur; size hiçbir şey sorulmaz:

- Dosyanın CRS'si doğruysa (veriyi o sistemin kullanım alanına koyuyorsa) aynen kullanılır.
- CRS yoksa ya da yanlışsa (ham DXF, `.prj`'siz SHP, NetCAD çizimi...), bölgede kullanılan **tüm EPSG sistemleri** (UTM, TM, Gauss-Krüger, ulusal ızgaralar) denenir. Veriyi projenizdeki katmanların bulunduğu yere ve sistemin kendi kullanım alanına oturtan seçilir.
- Proje boşsa harita penceresinde görünen alan, o da yoksa proje CRS'sinin kullanım alanı ipucu olarak kullanılır.
- Bulunan sistem işlem sonunda mesaj çubuğunda yazar, ör. *Kaynak CRS otomatik bulundu: ED50 / UTM zone 36N (EPSG:23036)*.

NCZ verisi doğrudan proje CRS'sine dönüştürülür. Diğer dosyalar değiştirilmez; bulunan CRS katmana atanır ve QGIS veriyi doğru yerde gösterir.

### NCZ ayrıntıları

- Ek yazılım gerekmez; dosya yerleşik okuyucuyla açılır.
- NetCAD tabakaları ve renkleri korunur, lejantta her tabaka ayrı açılıp kapatılabilir.
- Yazılar gerçek yükseklik ve açılarıyla etiket olarak gösterilir; yaylar ve daireler korunur.
- Türkçe karakterler (UTF-8 ve Windows-1254) doğru okunur.

## Dışa Aktar

1. Katmanı seçin (pencere açılırken aktif katman seçili gelir).
2. Biçimi seçin: GeoPackage, Shapefile, DXF, KML, KMZ, GeoJSON.
3. Hedef CRS'yi seçin.
4. **Tüm Katmanı Aktar** her şeyi, **Seçili Alanı Gönder** yalnızca haritada seçili objeleri yazar.

Notlar:
- Karakter kodlaması her zaman UTF-8'dir.
- KML/KMZ standardı gereği bu biçimlerde hedef CRS WGS 84'e kilitlenir.
- DXF çıktısında tabaka adları korunur; NetCAD ve AutoCAD'de tabakalar ayrı görünür.

## Bilinen sınırlar

- Karşılaştıracak hiçbir veri, harita görünümü ya da bölgesel proje CRS'si yoksa CRS'siz metrik veri için konum tahmin edilemez; bu durumda uyarı verilir.
- Aynı projeksiyonun farklı datumları (ör. ED50 ve WGS 84 UTM) birbirinden yalnızca 100–200 m farklıdır. Böyle bir belirsizlikte proje CRS'si ile aynı elipsoidi kullanan sistem tercih edilir.

## Dosya yapısı

```
veri_koprusu/
├── __init__.py            # classFactory giriş noktası
├── main_plugin.py         # menü / araç çubuğu
├── plugin_dialog.py       # pencere mantığı ve görünümü
├── plugin_dialog_base.ui  # arayüz (Qt Designer)
├── core/
│   ├── crs_detect.py      # otomatik kaynak CRS tespiti
│   ├── importer.py        # içe aktarma
│   ├── exporter.py        # dışa aktarma + CRS dönüşümü
│   ├── ncz_parser.py      # NetCAD NCZ okuyucu
│   └── compat.py          # QGIS 3 / 4 uyumluluğu
├── icon.svg / icon.png
├── metadata.txt
└── LICENSE
```

## Lisans

Bu program özgür yazılımdır; GNU Genel Kamu Lisansı sürüm 2 veya (tercihinize göre) daha sonraki bir sürümü altında dağıtılabilir. Ayrıntılar için `LICENSE` dosyasına bakın.
