# -*- coding: utf-8 -*-
"""
NetCAD .ncz ikili dosya okuyucusu (saf Python, QGIS bağımlılığı yok).

NCZ dosyası, art arda dizilmiş "blok"lardan oluşur. Her blok şu düzendedir::

    [1 bayt blok tipi][4 bayt uzunluk (little-endian)][... içerik ...]

Toplam blok boyu = uzunluk + 5 bayttır. Önemli blok tipleri:

* 6   : Tabaka (layer) adları tablosu
* 21  : Geometri kaydı (CAD)
* 22  : Geometri kaydı (GIS; içerik 28 bayt kaydırılmış)
* 25  : NetCAD sürüm bilgisi
* 28  : Adlandırılmış ayar blokları (MPROJ, TILED_XML, LEX.ST2 ...)

Geometri kaydında 6. bayt geometri tipini, 7. bayt tabaka kodunu, 37. bayt
renk kodunu taşır. Koordinatlar NetCAD jeodezik düzeninde (X=Kuzey, Y=Doğu)
saklandığı için okurken yer değiştirilir (x=Doğu, y=Kuzey).

Bu modül yalnızca okur; dosyayı hiçbir şekilde değiştirmez.
"""

from .i18n import t
import math
import re
import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# Geometri tipi kodları -> okunabilir ad
GEOM_POINT = "Point"
GEOM_LINE = "Line"
GEOM_CIRCLE = "Circle"
GEOM_ARC = "Arc"
GEOM_TEXT = "Text"
GEOM_SYMBOL = "Symbol"
GEOM_POLYLINE = "Polyline"
GEOM_POLYGON = "Polygon"
GEOM_BOX = "Box"
GEOM_SHEET = "MapSheet"
GEOM_TRIANGLE = "Triangle"
GEOM_BLOCK = "Block"
GEOM_SMART = "SmartObject"

# İçinde iç içe geometri blokları barındırabilen kapsayıcı blok tipleri
_CONTAINER_TYPES = {0, 5, 14, 48, 108, 111, 132, 150, 180}

# NetCAD MPROJ bloğundaki datum kodları
_MPROJ_DATUMS = {0: "WGS84", 1: "ITRF96", 4: "ED50", 254: "ED50"}

# Koordinat geçerlilik sınırı (metre); bozuk kayıtları elemek için
_COORD_LIMIT = 1.0e8


@dataclass
class NczEntity:
    """NCZ içinden okunan tek bir çizim nesnesi."""

    kind: str
    layer_code: int
    layer_name: str = ""
    color: Optional[Tuple[int, int, int]] = None
    name: str = ""
    text: str = ""
    height: float = 0.0
    rotation: float = 0.0
    radius: float = 0.0
    start_angle: float = 0.0
    end_angle: float = 0.0
    nested: bool = False
    # (x=Doğu, y=Kuzey, z) üçlüleri
    coords: List[Tuple[float, float, float]] = field(default_factory=list)


@dataclass
class NczDocument:
    """Bir NCZ dosyasının çözümlenmiş içeriği."""

    entities: List[NczEntity] = field(default_factory=list)
    layer_names: List[str] = field(default_factory=list)
    layer_colors: List[Tuple[int, int, int]] = field(default_factory=list)
    version: str = ""
    epsg: Optional[int] = None
    projection_text: str = ""
    unsupported: Dict[int, int] = field(default_factory=dict)


class NczParseError(Exception):
    """NCZ dosyası okunamadığında fırlatılır."""


def decode_text(raw: bytes) -> str:
    """NetCAD metnini çözer.

    Yeni sürümler bazı adları UTF-8, eskiler Windows-1254 (Türkçe) olarak
    yazar. Önce katı UTF-8 denenir, olmazsa cp1254 kullanılır; böylece
    "SULAMAALANÄ±" gibi bozuk görünümler "SULAMAALANı" olarak düzelir.
    """
    raw = raw.split(b"\0", 1)[0]
    if not raw:
        return ""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1254", errors="replace")
    # Kontrol karakterlerini temizle
    return "".join(ch for ch in text if ch >= " " or ch == "\t").strip()


def epsg_from_mproj(datum: str, projection: int, zone: int) -> Optional[int]:
    """MPROJ (datum / dilim tipi / dilim) bilgisinden EPSG kodu türetir.

    :param datum: "ED50", "ITRF96" veya "WGS84"
    :param projection: 2 = 6 derecelik UTM, 3 = 3 derecelik TM
    :param zone: UTM dilim numarası ya da TM orta meridyeni
    :returns: EPSG kodu veya bilinmiyorsa None
    """
    if projection == 2 and 35 <= zone <= 38:  # 6° UTM
        return {"ED50": 23000, "WGS84": 32600, "ITRF96": 32600}[datum] + zone
    if projection == 3:  # 3° TM; dilim değeri orta meridyen (27..45) olabilir
        meridians = (27, 30, 33, 36, 39, 42, 45)
        if zone not in meridians and 1 <= zone <= 7:
            zone = meridians[zone - 1]
        if zone in meridians:
            index = meridians.index(zone)
            if datum == "ITRF96":
                return 5253 + index
            if datum == "ED50":
                return 2319 + index
    return None


class NczParser:
    """NCZ ikili dosyasını :class:`NczDocument` nesnesine dönüştürür.

    Kullanım::

        doc = NczParser("dosya.ncz").parse()
        for entity in doc.entities:
            print(entity.kind, entity.layer_name, entity.coords[:1])
    """

    def __init__(self, path: str):
        self.path = path
        self.data = b""
        self.doc = NczDocument()

    # ------------------------------------------------------------------ #
    # Düşük seviyeli okuyucular
    # ------------------------------------------------------------------ #
    def _u8(self, pos: int) -> int:
        return self.data[pos] if 0 <= pos < len(self.data) else 0

    def _u32(self, pos: int) -> int:
        if pos < 0 or pos + 4 > len(self.data):
            return 0
        return struct.unpack_from("<I", self.data, pos)[0]

    def _f64(self, pos: int) -> float:
        if pos < 0 or pos + 8 > len(self.data):
            return float("nan")
        return struct.unpack_from("<d", self.data, pos)[0]

    def _f32(self, pos: int) -> float:
        if pos < 0 or pos + 4 > len(self.data):
            return float("nan")
        return struct.unpack_from("<f", self.data, pos)[0]

    def _pstr(self, len_pos: int, max_len: int = 250) -> str:
        """Uzunluk önekli (Pascal tipi) metni okur."""
        length = self._u8(len_pos)
        if length <= 0 or length > max_len or len_pos + 1 + length > len(self.data):
            return ""
        return decode_text(self.data[len_pos + 1: len_pos + 1 + length])

    def _positive_f32(self, pos: int) -> Optional[float]:
        value = self._f32(pos)
        if not math.isfinite(value) or value <= 0.0 or value > 1.0e5:
            return None
        return float(value)

    @staticmethod
    def _valid(a: float, b: float) -> bool:
        return (math.isfinite(a) and math.isfinite(b)
                and abs(a) <= _COORD_LIMIT and abs(b) <= _COORD_LIMIT)

    @staticmethod
    def _xy(north: float, east: float, z: float = 0.0) -> Tuple[float, float, float]:
        """NetCAD (Kuzey, Doğu) sırasını CBS (Doğu, Kuzey) sırasına çevirir."""
        z = z if math.isfinite(z) else 0.0
        return (east, north, z)

    # ------------------------------------------------------------------ #
    # Ana akış
    # ------------------------------------------------------------------ #
    def parse(self) -> NczDocument:
        """Dosyayı okur ve tüm desteklenen nesneleri döndürür.

        :raises NczParseError: Dosya okunamaz veya NCZ yapısında değilse.
        """
        try:
            with open(self.path, "rb") as handle:
                self.data = handle.read()
        except OSError as exc:
            raise NczParseError(t("Dosya açılamadı: {}").format(exc)) from exc

        if len(self.data) < 16:
            raise NczParseError(t("Dosya boş veya NCZ biçiminde değil."))

        self._walk_blocks()
        self._finalize()
        if not self.doc.entities:
            raise NczParseError(t("NCZ içinde okunabilir geometri bulunamadı."))
        return self.doc

    def _walk_blocks(self):
        """Dosyadaki blokları sırayla dolaşır.

        Uzunluk alanı tutarsız olan baytlarda bir bayt ilerleyip yeniden
        senkronize olunur; böylece bilinmeyen/bozuk bölümler atlanır.
        """
        data = self.data
        cursor = 0
        size = len(data)
        while cursor + 5 < size:
            body = self._u32(cursor + 1) + 4      # tip baytı hariç blok boyu
            total = body + 1
            if body < 4 or cursor + total > size:
                cursor += 1
                continue

            block_type = data[cursor]
            if block_type == 25 and not self.doc.version:
                self.doc.version = self._pstr(cursor + 5)
            elif block_type == 28:
                self._read_named_block(cursor, body)
            elif block_type == 6:
                self._read_layer_table(cursor)
            elif block_type in (21, 22) and body >= 7:
                self._read_geometry(cursor, body, 28 if block_type == 22 else 0, False)
            elif block_type in _CONTAINER_TYPES:
                self._read_container(cursor, body)
            cursor += total

    def _read_named_block(self, pos: int, body: int):
        """MPROJ / TILED_XML / LEX.ST2 ayar bloklarını okur."""
        name = self._pstr(pos + 5)
        if name == "MPROJ":
            datum = _MPROJ_DATUMS.get(self._u8(pos + 17))
            projection = self._u8(pos + 16)
            zone = self._u8(pos + 21)
            if datum:
                kind = {1: "Coğrafi", 2: "6°", 3: "3°"}.get(projection, "?")
                self.doc.projection_text = "{} / {} / {}".format(datum, kind, zone)
                if self.doc.epsg is None:
                    self.doc.epsg = epsg_from_mproj(datum, projection, zone)
        elif name == "TILED_XML":
            chunk = self.data[pos: pos + body + 1]
            match = re.search(rb"SRS\s*[:=]\s*\"?(?:EPSG:)?(\d{4,6})", chunk)
            if match:
                # TILED_XML'deki açık EPSG, MPROJ tahmininden önceliklidir
                self.doc.epsg = int(match.group(1))
        elif name == "LEX.ST2":
            count = self._u8(pos + 20)
            for index in range(count):
                item = pos + 23 + index * 256 + 56
                if item + 3 > len(self.data):
                    break
                rgb = (self.data[item], self.data[item + 1], self.data[item + 2])
                self.doc.layer_colors.append(rgb)

    def _read_layer_table(self, pos: int):
        """Tabaka adları tablosunu okur (her kayıt 29 bayt)."""
        count = self._u8(pos + 16) + self._u8(pos + 17) * 256
        for index in range(count):
            item = pos + 18 + index * 29
            if item + 29 > len(self.data):
                break
            name = self._pstr(item + 4, 24)
            if name:
                self.doc.layer_names.append(name)

    def _read_container(self, pos: int, body: int):
        """Kapsayıcı blokların içindeki (blok tanımı vb.) geometrileri okur."""
        data = self.data
        cursor = pos + 5
        end = pos + body
        while cursor + 6 < end:
            if data[cursor] not in (21, 22) or data[cursor + 5] != data[cursor + 6]:
                cursor += 1
                continue
            inner = self._u32(cursor + 1) + 4
            if inner < 7 or cursor + inner + 1 > end:
                cursor += 1
                continue
            self._read_geometry(cursor, inner, 28 if data[cursor] == 22 else 0, True)
            cursor += inner + 1

    # ------------------------------------------------------------------ #
    # Geometri okuyucular
    # ------------------------------------------------------------------ #
    def _add(self, kind: str, pos: int, coords, nested: bool, **extra):
        entity = NczEntity(kind=kind, layer_code=self._u8(pos + 7),
                           coords=list(coords), nested=nested, **extra)
        entity.color = self._color_from_code(self._u8(pos + 37))
        self.doc.entities.append(entity)

    @staticmethod
    def _color_from_code(code: int) -> Optional[Tuple[int, int, int]]:
        """Nesneye özel renk kodu (0 = tabaka rengi kullanılır)."""
        if code == 1:
            return (0, 0, 255)
        if code == 255:
            return (255, 0, 0)
        return None

    def _read_geometry(self, pos: int, body: int, gis: int, nested: bool):
        """Geometri tipine göre ilgili okuyucuya yönlendirir."""
        geometry_type = self._u8(pos + 6)
        readers = {
            1: self._read_point, 2: self._read_line, 3: self._read_circle,
            4: self._read_arc, 5: self._read_text, 6: self._read_symbol,
            7: self._read_polyline, 9: self._read_curve, 10: self._read_box,
            11: self._read_sheet, 12: self._read_triangle,
            13: self._read_block_ref, 15: self._read_smart,
        }
        reader = readers.get(geometry_type)
        if reader is None:
            self.doc.unsupported[geometry_type] = self.doc.unsupported.get(geometry_type, 0) + 1
            return
        try:
            reader(pos, body, gis, nested)
        except (struct.error, IndexError, ValueError, OverflowError):
            # Tek bir bozuk kayıt tüm dosyayı durdurmasın
            self.doc.unsupported[geometry_type] = self.doc.unsupported.get(geometry_type, 0) + 1

    def _origin(self, pos: int):
        """Kaydın ilk (ana) koordinatını döndürür: (kuzey, doğu, z)."""
        north = self._f64(pos + 8)
        east = self._f64(pos + 16)
        z = self._f32(pos + 24)
        if z == 0:
            z = self._f32(pos + 28)
        return north, east, z

    def _read_point(self, pos, body, gis, nested):
        n, e, z = self._origin(pos)
        if self._valid(n, e):
            self._add(GEOM_POINT, pos, [self._xy(n, e, z)], nested,
                      name=self._pstr(pos + gis + 86))

    def _read_line(self, pos, body, gis, nested):
        n1, e1 = self._f64(pos + 8), self._f64(pos + 16)
        n2, e2 = self._f64(pos + body - 19), self._f64(pos + body - 11)
        if self._valid(n1, e1) and self._valid(n2, e2):
            self._add(GEOM_LINE, pos, [self._xy(n1, e1, self._f32(pos + 24)),
                                       self._xy(n2, e2, self._f32(pos + body - 3))], nested)

    def _read_circle(self, pos, body, gis, nested):
        n, e, z = self._origin(pos)
        radius = abs(self._f64(pos + 50) - self._f64(pos + 66)) / 2.0
        if self._valid(n, e) and math.isfinite(radius) and radius > 0:
            self._add(GEOM_CIRCLE, pos, [self._xy(n, e, z)], nested, radius=radius)

    def _read_arc(self, pos, body, gis, nested):
        n, e, z = self._origin(pos)
        radius = self._f64(pos + gis + 86)
        if self._valid(n, e) and math.isfinite(radius) and radius > 0:
            self._add(GEOM_ARC, pos, [self._xy(n, e, z)], nested, radius=radius,
                      start_angle=self._f64(pos + gis + 104),
                      end_angle=self._f64(pos + gis + 112))

    def _read_text(self, pos, body, gis, nested):
        n, e, z = self._origin(pos)
        if not self._valid(n, e):
            return
        text = (self._pstr(pos + gis + 97) or self._pstr(pos + gis + 86)
                or self._pstr(pos + 97) or self._pstr(pos + 86))
        height = self._positive_f32(pos + gis + 86) or self._positive_f32(pos + 86)
        if not text or height is None:
            return
        rotation = math.degrees(self._f32(pos + gis + 90))
        self._add(GEOM_TEXT, pos, [self._xy(n, e, z)], nested, text=text,
                  height=height, rotation=rotation % 360.0 if math.isfinite(rotation) else 0.0)

    def _read_symbol(self, pos, body, gis, nested):
        n, e, z = self._origin(pos)
        if not self._valid(n, e):
            return
        code = self._u8(pos + gis + 94)
        size = self._positive_f32(pos + gis + 86) or self._positive_f32(pos + 86) or 5.0
        rotation = math.degrees(self._f32(pos + gis + 90))
        self._add(GEOM_SYMBOL, pos, [self._xy(n, e, z)], nested, name="S{}".format(code),
                  height=size, rotation=rotation % 360.0 if math.isfinite(rotation) else 0.0)

    def _read_polyline(self, pos, body, gis, nested):
        """Çoklu çizgi; kapalıysa alan (poligon) olarak işaretlenir."""
        label = self._pstr(pos + gis + 86)
        count = (body + 1 - 113 - gis) // 24
        coords = []
        for index in range(max(0, count)):
            p = pos + gis + 113 + index * 24
            if p + 24 > len(self.data):
                break
            n, e, z = self._f64(p), self._f64(p + 8), self._f64(p + 16)
            if self._valid(n, e):
                coords.append(self._xy(n, e, z))
        if len(coords) < 2:
            return
        closed = _is_closed(coords)
        if closed and not _same(coords[0], coords[-1]):
            coords.append(coords[0])
        self._add(GEOM_POLYGON if closed else GEOM_POLYLINE, pos, coords, nested, text=label)

    def _read_curve(self, pos, body, gis, nested):
        """Sıkıştırılmış eğri: başlangıç + 18 baytlık float ofset kayıtları."""
        on, oe = self._f64(pos + 8), self._f64(pos + 16)
        if not self._valid(on, oe):
            return
        end = pos + body + 1
        coords = []
        bad = 0
        for p in range(pos + gis + 122, end - 7, 18):
            dn, de = self._f32(p), self._f32(p + 4)
            n, e = on + dn, oe + de
            if not self._valid(n, e):
                bad += 1
                if coords and bad >= 4:
                    break
                continue
            bad = 0
            point = self._xy(n, e)
            if coords and _same(coords[-1], point, 1e-4):
                continue
            coords.append(point)
        if len(coords) >= 2:
            self._add(GEOM_POLYLINE, pos, coords, nested)

    def _read_box(self, pos, body, gis, nested):
        """Döndürülmüş dikdörtgen (sol-alt köşe + açı + genişlik/yükseklik)."""
        n1, e1 = self._f64(pos + 8), self._f64(pos + 16)
        n2, e2 = self._f64(pos + gis + 104), self._f64(pos + gis + 112)
        if not (self._valid(n1, e1) and self._valid(n2, e2)):
            return
        width, height = abs(n2 - n1), abs(e2 - e1)
        angle = self._f32(pos + gis + 120)
        angle = angle if math.isfinite(angle) else 0.0
        # NetCAD düzleminde (kuzey, doğu) dört köşe
        bn, be = math.cos(angle), -math.sin(angle)
        sn, se = math.sin(angle), math.cos(angle)
        corners = [
            (n1, e1),
            (n1 + bn * width, e1 + be * width),
            (n1 + bn * width + sn * height, e1 + be * width + se * height),
            (n1 + sn * height, e1 + se * height),
        ]
        coords = [self._xy(n, e) for n, e in corners] + [self._xy(*corners[0])]
        self._add(GEOM_BOX, pos, coords, nested, rotation=math.degrees(angle) % 360.0,
                  text=_find_plan_name(self.data[pos: pos + body + 1]))

    def _read_sheet(self, pos, body, gis, nested):
        """Pafta çerçevesi (eksenlere paralel dikdörtgen)."""
        n1, e1 = self._f64(pos + 50), self._f64(pos + 58)
        n2, e2 = self._f64(pos + 66), self._f64(pos + 74)
        if not (self._valid(n1, e1) and self._valid(n2, e2)):
            return
        if abs(n2 - n1) < 1e-3 or abs(e2 - e1) < 1e-3:
            return
        nmin, nmax, emin, emax = min(n1, n2), max(n1, n2), min(e1, e2), max(e1, e2)
        ring = [(nmin, emin), (nmax, emin), (nmax, emax), (nmin, emax), (nmin, emin)]
        name = ""
        for p in range(pos + 86, min(pos + body + 1, len(self.data)) - 2):
            name = self._pstr(p, 64)
            if name:
                break
        self._add(GEOM_SHEET, pos, [self._xy(n, e) for n, e in ring], nested, text=name)

    def _read_triangle(self, pos, body, gis, nested):
        pts = [(self._f64(pos + 8), self._f64(pos + 16)),
               (self._f64(pos + 86), self._f64(pos + 94)),
               (self._f64(pos + 106), self._f64(pos + 114))]
        if not all(self._valid(n, e) for n, e in pts):
            return
        (an, ae), (bn, be), (cn, ce) = pts
        if abs((bn - an) * (ce - ae) - (be - ae) * (cn - an)) <= 1e-4:
            return
        coords = [self._xy(n, e) for n, e in pts] + [self._xy(*pts[0])]
        self._add(GEOM_TRIANGLE, pos, coords, nested)

    def _read_block_ref(self, pos, body, gis, nested):
        n, e, z = self._origin(pos)
        if not self._valid(n, e):
            return
        name = ""
        for p in range(pos + gis + 86, min(pos + body + 1, len(self.data)) - 2):
            name = self._pstr(p, 64)
            if name:
                break
        rotation = math.degrees(self._f32(pos + gis + 118))
        self._add(GEOM_BLOCK, pos, [self._xy(n, e, z)], nested, name=name,
                  rotation=rotation % 360.0 if math.isfinite(rotation) else 0.0)

    def _read_smart(self, pos, body, gis, nested):
        """Akıllı nesne (ör. çizelge/kutu); döndürülmüş dikdörtgen olarak alınır."""
        n1, e1 = self._f64(pos + 8), self._f64(pos + 16)
        if not self._valid(n1, e1):
            return
        width, height = self._f64(pos + 169), self._f64(pos + 177)
        if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height <= 0:
            n2, e2 = self._f64(pos + 66), self._f64(pos + 74)
            if not self._valid(n2, e2):
                return
            width, height = abs(n2 - n1), abs(e2 - e1)
        if width < 1e-3 or height < 1e-3:
            return
        grads = self._f32(pos + 82)
        angle = math.radians((grads * 0.9) % 360.0) if math.isfinite(grads) else 0.0
        bn, be = math.sin(angle), math.cos(angle)
        sn, se = math.cos(angle), -math.sin(angle)
        corners = [
            (n1, e1),
            (n1 + bn * width, e1 + be * width),
            (n1 + bn * width + sn * height, e1 + be * width + se * height),
            (n1 + sn * height, e1 + se * height),
        ]
        coords = [self._xy(n, e) for n, e in corners] + [self._xy(*corners[0])]
        self._add(GEOM_SMART, pos, coords, nested, rotation=math.degrees(angle))

    # ------------------------------------------------------------------ #
    # Son işlemler
    # ------------------------------------------------------------------ #
    def _finalize(self):
        """Tabaka adı ve rengini nesnelere işler."""
        names = self.doc.layer_names
        colors = self.doc.layer_colors
        for entity in self.doc.entities:
            code = entity.layer_code
            entity.layer_name = _pick(names, code) or "TABAKA_{}".format(code)
            if entity.color is None:
                rgb = _pick(colors, code)
                if rgb is not None:
                    # NetCAD'de (0,0,0..1) "varsayılan siyah" anlamındadır
                    entity.color = (0, 0, 0) if rgb[0] == 0 and rgb[1] == 0 and rgb[2] <= 1 else rgb


def _pick(items, code):
    """NCZ tabaka kodu 0 veya 1 tabanlı olabilir; ikisini de dener."""
    if 0 <= code < len(items):
        return items[code]
    if 0 <= code - 1 < len(items):
        return items[code - 1]
    return None


def _same(a, b, tol=1e-3) -> bool:
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def _is_closed(coords) -> bool:
    """Çoklu çizginin kapalı (alan) olup olmadığına karar verir.

    İlk ve son nokta çakışıyorsa kapalıdır. Çakışmıyorsa, aradaki boşluk ilk
    ve son kenarın kısa olanının %20'sinden küçükse "neredeyse kapalı" kabul
    edilir (NetCAD'de çizimden kalan küçük açıklıklar için).
    """
    if len(coords) < 4:
        return False
    if _same(coords[0], coords[-1]):
        return True
    if len(coords) < 5:
        return False
    gap = math.dist(coords[0][:2], coords[-1][:2])
    ref = min(math.dist(coords[0][:2], coords[1][:2]), math.dist(coords[-2][:2], coords[-1][:2]))
    return ref > 1e-3 and gap <= max(ref * 0.2, 0.05)


def _find_plan_name(chunk: bytes) -> str:
    """Kutu nesnelerinde 'plan123' biçimli pafta/plan adını arar."""
    match = re.search(rb"(?i)plan\d{1,28}", chunk)
    return match.group(0).decode("ascii") if match else ""
