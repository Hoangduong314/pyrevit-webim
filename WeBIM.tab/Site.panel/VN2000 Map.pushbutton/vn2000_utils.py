# -*- coding: utf-8 -*-
"""
vn2000_utils.py
Cac ham tien ich chuyen doi toa do VN2000 (Transverse Mercator, ellipsoid WGS84)
sang WGS84 (lat/long), dung cho cong cu VN2000Map.

Quy uoc VN2000 (theo chuan trac dia Viet Nam, dong bo voi cong cu "Input locating"
da co san trong extension nay):
    - X_VN2000 = Northing (huong Bac), don vi met.
    - Y_VN2000 = Easting  (huong Dong), don vi met.
    - He so ty le bien dang chieu dai mac dinh k0 = 0.9999 (mui chieu 3 do).
    - False Easting mac dinh = 500000 m, False Northing = 0 m.

KHONG phu thuoc pyproj / GDAL - chi dung math thuan Python (chuan Snyder / USGS
Professional Paper 1395, cung cong thuc duoc dung trong PROJ/pyproj) de tuong
thich ca engine IronPython 2.7 lan CPython 3 cua pyRevit, khong can pip install.
"""
from __future__ import division
import math

# Tham so ellipsoid WGS84
WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563

DEFAULT_K0 = 0.9999
DEFAULT_FALSE_EASTING = 500000.0
DEFAULT_FALSE_NORTHING = 0.0


def _deg2rad(d):
    return d * math.pi / 180.0


def _rad2deg(r):
    return r * 180.0 / math.pi


def parse_central_meridian(text):
    """
    Doc gia tri kinh tuyen truc (central meridian) tu chuoi nguoi dung nhap.
    Ho tro nhieu dinh dang thuong gap trong ho so khao sat VN:
        "105.75"              -> 105.75
        "105,75"              -> 105.75   (dau phay lam dau thap phan)
        "105 45"              -> 105 + 45/60 = 105.75      (do, phut)
        "105 45 0"            -> do, phut, giay
        "105d45m" / "105°45'" -> 105.75
    """
    if text is None:
        raise ValueError("Chua nhap kinh tuyen truc.")
    t = text.strip()
    if not t:
        raise ValueError("Chua nhap kinh tuyen truc.")

    cleaned = t.replace(u"°", " ").replace("'", " ").replace('"', " ")
    cleaned = cleaned.replace("d", " ").replace("D", " ")
    cleaned = cleaned.replace("m", " ").replace("M", " ")
    cleaned = cleaned.replace(",", ".")

    parts = [p for p in cleaned.split() if p]

    if not parts:
        raise ValueError("Khong doc duoc gia tri kinh tuyen truc: '{}'".format(text))

    if len(parts) == 1:
        return float(parts[0])

    deg = float(parts[0])
    minute = float(parts[1])
    sec = float(parts[2]) if len(parts) >= 3 else 0.0
    sign = -1.0 if deg < 0 else 1.0
    return sign * (abs(deg) + minute / 60.0 + sec / 3600.0)


def tm_inverse(easting_m, northing_m, lon0_deg,
               k0=DEFAULT_K0,
               false_easting=DEFAULT_FALSE_EASTING,
               false_northing=DEFAULT_FALSE_NORTHING,
               a=WGS84_A, f=WGS84_F):
    """
    Chuyen doi NGUOC tu Transverse Mercator (VN2000: Easting, Northing - met)
    sang toa do dia ly WGS84 (lat, lon - do thap phan).

    Cong thuc chuan Snyder / USGS Professional Paper 1395 (footpoint latitude
    method), dung trong hau het cac thu vien GIS (PROJ, pyproj, ArcGIS...).

    Tra ve: (lat_deg, lon_deg)
    """
    b = a * (1.0 - f)
    e2 = (a * a - b * b) / (a * a)
    ep2 = (a * a - b * b) / (b * b)

    x = easting_m - false_easting
    y = northing_m - false_northing

    M = y / k0

    e1 = (1.0 - math.sqrt(1.0 - e2)) / (1.0 + math.sqrt(1.0 - e2))

    mu = M / (a * (1.0 - e2 / 4.0 - 3.0 * e2 ** 2 / 64.0 - 5.0 * e2 ** 3 / 256.0))

    phi1 = (mu
            + (3.0 * e1 / 2.0 - 27.0 * e1 ** 3 / 32.0) * math.sin(2.0 * mu)
            + (21.0 * e1 ** 2 / 16.0 - 55.0 * e1 ** 4 / 32.0) * math.sin(4.0 * mu)
            + (151.0 * e1 ** 3 / 96.0) * math.sin(6.0 * mu)
            + (1097.0 * e1 ** 4 / 512.0) * math.sin(8.0 * mu))

    sin_phi1 = math.sin(phi1)
    cos_phi1 = math.cos(phi1)
    tan_phi1 = math.tan(phi1)

    C1 = ep2 * cos_phi1 ** 2
    T1 = tan_phi1 ** 2
    N1 = a / math.sqrt(1.0 - e2 * sin_phi1 ** 2)
    R1 = a * (1.0 - e2) / (1.0 - e2 * sin_phi1 ** 2) ** 1.5
    D = x / (N1 * k0)

    lat = (phi1 - (N1 * tan_phi1 / R1) *
           (D ** 2 / 2.0
            - (5.0 + 3.0 * T1 + 10.0 * C1 - 4.0 * C1 ** 2 - 9.0 * ep2) * D ** 4 / 24.0
            + (61.0 + 90.0 * T1 + 298.0 * C1 + 45.0 * T1 ** 2 - 252.0 * ep2 - 3.0 * C1 ** 2) * D ** 6 / 720.0))

    lon = (_deg2rad(lon0_deg)
           + (D
              - (1.0 + 2.0 * T1 + C1) * D ** 3 / 6.0
              + (5.0 - 2.0 * C1 + 28.0 * T1 - 3.0 * C1 ** 2 + 8.0 * ep2 + 24.0 * T1 ** 2) * D ** 5 / 120.0)
           / cos_phi1)

    return _rad2deg(lat), _rad2deg(lon)


def tm_forward(lat_deg, lon_deg, lon0_deg,
               k0=DEFAULT_K0,
               false_easting=DEFAULT_FALSE_EASTING,
               false_northing=DEFAULT_FALSE_NORTHING,
               a=WGS84_A, f=WGS84_F):
    """
    Chuyen doi XUOI tu WGS84 (lat, lon - do) sang Transverse Mercator
    (VN2000: Easting, Northing - met). Cong thuc Snyder / USGS PP 1395.

    Dung de anh xa nguoc khung anh tai ve (theo lat/lon) tro lai he VN2000,
    bao dam anh duoc dat DUNG kich thuoc & vi tri trong Revit.

    Tra ve: (easting_m, northing_m)
    """
    b = a * (1.0 - f)
    e2 = (a * a - b * b) / (a * a)
    ep2 = (a * a - b * b) / (b * b)

    phi = _deg2rad(lat_deg)
    lam = _deg2rad(lon_deg) - _deg2rad(lon0_deg)

    sin_phi = math.sin(phi)
    cos_phi = math.cos(phi)
    tan_phi = math.tan(phi)

    N = a / math.sqrt(1.0 - e2 * sin_phi ** 2)
    T = tan_phi ** 2
    C = ep2 * cos_phi ** 2
    A = cos_phi * lam

    M = a * ((1.0 - e2 / 4.0 - 3.0 * e2 ** 2 / 64.0 - 5.0 * e2 ** 3 / 256.0) * phi
             - (3.0 * e2 / 8.0 + 3.0 * e2 ** 2 / 32.0 + 45.0 * e2 ** 3 / 1024.0) * math.sin(2.0 * phi)
             + (15.0 * e2 ** 2 / 256.0 + 45.0 * e2 ** 3 / 1024.0) * math.sin(4.0 * phi)
             - (35.0 * e2 ** 3 / 3072.0) * math.sin(6.0 * phi))

    easting = false_easting + k0 * N * (
        A
        + (1.0 - T + C) * A ** 3 / 6.0
        + (5.0 - 18.0 * T + T ** 2 + 72.0 * C - 58.0 * ep2) * A ** 5 / 120.0
    )

    northing = false_northing + k0 * (
        M + N * tan_phi * (
            A ** 2 / 2.0
            + (5.0 - T + 9.0 * C + 4.0 * C ** 2) * A ** 4 / 24.0
            + (61.0 - 58.0 * T + T ** 2 + 600.0 * C - 330.0 * ep2) * A ** 6 / 720.0
        )
    )

    return easting, northing


# ==============================================================================
# CHUYEN DOI DATUM VN-2000  <->  WGS-84  (7 tham so Helmert, EPSG:6960)
# Quy uoc xoay: Coordinate Frame. Nguon: Cuc Do dac va Ban do Viet Nam
# (tuong ung Quyet dinh 05/2007/QD-BTNMT).
#
# LUU Y THUC TE: phep chuyen nay dich vi tri toi ~220 m. RAT NHIEU du lieu khao
# sat o VN tren thuc te da o dang "coi VN-2000 trung WGS-84" (do do bang GPS
# roi dung truc tiep), nen MAC DINH KHONG ap dung. Chi bat khi doi chieu thuc te
# cho thay lech khoang 200-230 m deu theo ca hai phuong.
# ==============================================================================
DATUM_DX, DATUM_DY, DATUM_DZ = -191.90441429, -39.30318279, -111.45032835
DATUM_RX, DATUM_RY, DATUM_RZ = -0.00928836, 0.01975479, -0.00427372  # giay
DATUM_SCALE_PPM = 0.252906278
_AS2RAD = math.pi / (180.0 * 3600.0)


def _geodetic_to_ecef(lat_deg, lon_deg, h=0.0, a=WGS84_A, f=WGS84_F):
    e2 = f * (2.0 - f)
    p, l = _deg2rad(lat_deg), _deg2rad(lon_deg)
    N = a / math.sqrt(1.0 - e2 * math.sin(p) ** 2)
    return ((N + h) * math.cos(p) * math.cos(l),
            (N + h) * math.cos(p) * math.sin(l),
            (N * (1.0 - e2) + h) * math.sin(p))


def _ecef_to_geodetic(x, y, z, a=WGS84_A, f=WGS84_F):
    e2 = f * (2.0 - f)
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1.0 - e2))
    h = 0.0
    for _ in range(8):
        N = a / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
        h = p / math.cos(lat) - N
        lat = math.atan2(z, p * (1.0 - e2 * N / (N + h)))
    return _rad2deg(lat), _rad2deg(lon), h


def _helmert_coordinate_frame(x, y, z, dx, dy, dz, rx, ry, rz, s_ppm):
    rx, ry, rz = rx * _AS2RAD, ry * _AS2RAD, rz * _AS2RAD
    s = 1.0 + s_ppm * 1e-6
    return (dx + s * (x + rz * y - ry * z),
            dy + s * (-rz * x + y + rx * z),
            dz + s * (ry * x - rx * y + z))


def vn2000_to_wgs84_datum(lat_deg, lon_deg, h=0.0):
    """Toa do dia ly tren datum VN-2000 -> datum WGS-84."""
    x, y, z = _geodetic_to_ecef(lat_deg, lon_deg, h)
    x, y, z = _helmert_coordinate_frame(
        x, y, z, DATUM_DX, DATUM_DY, DATUM_DZ,
        DATUM_RX, DATUM_RY, DATUM_RZ, DATUM_SCALE_PPM)
    la, lo, hh = _ecef_to_geodetic(x, y, z)
    return la, lo, hh


def wgs84_to_vn2000_datum(lat_deg, lon_deg, h=0.0):
    """Chieu nguoc lai: datum WGS-84 -> datum VN-2000."""
    x, y, z = _geodetic_to_ecef(lat_deg, lon_deg, h)
    x, y, z = _helmert_coordinate_frame(
        x, y, z, -DATUM_DX, -DATUM_DY, -DATUM_DZ,
        -DATUM_RX, -DATUM_RY, -DATUM_RZ, -DATUM_SCALE_PPM)
    la, lo, hh = _ecef_to_geodetic(x, y, z)
    return la, lo, hh


# ==============================================================================
# WEB MERCATOR (EPSG:3857) - he chieu ma cac dich vu anh ve tinh (ESRI, Google,
# Bing) dung. Yeu cau anh theo he nay giup khung anh KHONG bi server tu canh
# lai ty le (nguyen nhan gay lech vi tri khi yeu cau theo lat/lon EPSG:4326).
# ==============================================================================
MERCATOR_R = 6378137.0


def latlon_to_webmercator(lat_deg, lon_deg):
    x = MERCATOR_R * _deg2rad(lon_deg)
    lat_r = _deg2rad(max(min(lat_deg, 85.05112878), -85.05112878))
    y = MERCATOR_R * math.log(math.tan(math.pi / 4.0 + lat_r / 2.0))
    return x, y


def webmercator_to_latlon(x, y):
    lon = _rad2deg(x / MERCATOR_R)
    lat = _rad2deg(2.0 * math.atan(math.exp(y / MERCATOR_R)) - math.pi / 2.0)
    return lat, lon


def bbox_latlon_from_points(latlon_points):
    """latlon_points: list cac tuple (lat, lon). Tra ve (lat_min, lon_min, lat_max, lon_max)."""
    lats = [p[0] for p in latlon_points]
    lons = [p[1] for p in latlon_points]
    return min(lats), min(lons), max(lats), max(lons)


# ==============================================================================
# BANG KINH TUYEN TRUC VN2000 THEO TINH/THANH
# Nguon: bang kinh tuyen truc chinh thuc theo 34 don vi hanh chinh
# (ap dung tu 01/7/2025). Neu ho so khao sat cua du an ghi gia tri KHAC,
# LUON UU TIEN gia tri trong ho so khao sat.
# ==============================================================================
PROVINCE_MERIDIANS = [
    (u"-- Tu nhap kinh tuyen truc --", None),
    (u"An Giang", 104.75),
    (u"Bac Ninh", 107.00),
    (u"Ca Mau", 104.50),
    (u"Cao Bang", 105.75),
    (u"Dak Lak", 108.50),
    (u"Dien Bien", 103.00),
    (u"Dong Nai", 107.75),
    (u"Dong Thap", 105.00),
    (u"Gia Lai", 108.25),
    (u"Ha Tinh", 105.50),
    (u"Hung Yen", 105.50),
    (u"Khanh Hoa", 108.25),
    (u"Lai Chau", 104.75),
    (u"Lang Son", 107.25),
    (u"Lao Cai", 104.75),
    (u"Lam Dong", 107.75),
    (u"Nghe An", 104.75),
    (u"Ninh Binh", 105.00),
    (u"Phu Tho", 104.75),
    (u"Quang Ngai", 108.00),
    (u"Quang Ninh", 107.75),
    (u"Quang Tri", 106.00),
    (u"Son La", 104.00),
    (u"Tay Ninh", 105.75),
    (u"Thai Nguyen", 106.50),
    (u"Thanh Hoa", 105.00),
    (u"TP. Can Tho", 105.00),
    (u"TP. Da Nang", 107.75),
    (u"TP. Ha Noi", 105.00),
    (u"TP. Hai Phong", 105.75),
    (u"TP. Ho Chi Minh", 105.75),
    (u"TP. Hue", 107.00),
    (u"Tuyen Quang", 106.00),
    (u"Vinh Long", 105.50),
]


def format_meridian(value_deg):
    """105.0 -> '105°00\\''  ; 105.75 -> '105°45\\''"""
    if value_deg is None:
        return u""
    deg = int(value_deg)
    minutes = int(round((value_deg - deg) * 60.0))
    return u"{}°{:02d}'".format(deg, minutes)
