# -*- coding: utf-8 -*-
"""
pyRevit Tool: VN2000 Map
- Chon 1 vung hinh chu nhat tren mat bang (PickBox).
- Doc toa do that VN2000 (Easting/Northing) cua vung do thong qua Shared
  Coordinates hien tai cua du an (ActiveProjectLocation.GetProjectPosition) -
  DUNG QUY UOC TRUC nhu cong cu "Input locating" trong cung extension:
      VN2000 X (Northing) <-> Revit Y/NorthSouth
      VN2000 Y (Easting)  <-> Revit X/EastWest
  => Du an PHAI da thiet lap Shared Coordinates VN2000 chinh xac truoc
     (qua "Input locating" hoac Acquire Coordinates tu file CAD khao sat).
- Chuyen doi bbox VN2000 -> WGS84 (lat/long) bang cong thuc Transverse Mercator
  thuan Python (vn2000_utils.py), khong can pyproj/GDAL.
- Tai anh ve tinh (ESRI World Imagery - mien phi, hoac Google Static Maps neu
  co API Key) dung khung toa do da chon, dat vao Revit bang ImageInstance.
- Tuy chon: tai them du lieu do cao DEM toan cau (OpenTopoData, ~30m) va tao
  Toposolid (Revit 2024+) tren cung vung da chon.
- Tuy chon: tao NHA 3D HIEN TRANG (bao canh) dang khoi hop DirectShape, lay tu
  OpenStreetMap (Overpass API, mien phi) hoac tu file GeoJSON co san. Vi tri
  cac khoi nha dung dung phep bien doi VN2000 <-> noi bo o tren nen khop tuyet
  doi voi anh ve tinh va dia hinh. Sau khi tao, cac khoi duoc gop vao MOT Group
  de de an/hien, di chuyen hay xoa cung luc.

Xem huong dan chi tiet trong file Huong_Dan_Su_Dung.md cung thu muc.

GHI CHU KY THUAT: Script nay CHU Y KHONG dung shebang "#! python3" - de pyRevit
chay bang engine mac dinh (IronPython), vi pyrevit.forms.WPFWindow (dung de
hien hop thoai WPF/XAML) hien CHUA duoc ho tro khi chay duoi CPython
(loi "pyrevit.forms.WPFWindow is not currently supported under CPython").
Toan bo phan goi mang (System.Net.WebClient) va xu ly JSON deu da duoc viet
de tuong thich duoc ca IronPython 2.7 lan CPython 3 phong khi sau nay pyRevit
ho tro day du WPF duoi CPython va ban muon chuyen engine.
"""
from __future__ import print_function, division

__title__ = "VN2000\nMap"
__doc__ = (
    "Chon 1 vung chu nhat tren mat bang, tu dong lay anh ve tinh (va tuy chon "
    "ca dia hinh DEM) dung theo toa do VN2000 that cua du an, dat vao Revit."
)

import os
import sys
import json
import codecs
import math
import re
import time
import tempfile

import clr
from pyrevit import revit, DB, forms

clr.AddReference("System")
clr.AddReference("System.Net")
from System.Net import WebClient, ServicePointManager, SecurityProtocolType
from System.IO import File as DotNetFile
from System.Diagnostics import Process as DotNetProcess
from System.Text import Encoding as DotNetEncoding
from System import Uri
from System.Collections.Generic import List
from Autodesk.Revit.UI.Selection import PickBoxStyle

sys.path.insert(0, os.path.dirname(__file__))
import vn2000_utils

doc = revit.doc
uidoc = revit.uidoc

FT_TO_M = 0.3048


def m_to_ft(v_m):
    return v_m / FT_TO_M


def ft_to_m(v_ft):
    return v_ft * FT_TO_M


# ==============================================================================
# HTTP HELPERS (dung System.Net.WebClient de tuong thich moi engine, khong
# phu thuoc thu vien Python 'requests' co the chua duoc cai dat)
# ==============================================================================
def _ensure_tls12():
    try:
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12
    except Exception:
        pass


def http_download_to_file(url, path):
    """Tai du lieu nhi phan tu URL va ghi THANG ra file bang API .NET
    (System.IO.File.WriteAllBytes) - tranh hoan toan cac khac biet giua
    kieu 'bytes'/'str' cua Python 2 (IronPython) va Python 3 (CPython)."""
    _ensure_tls12()
    wc = WebClient()
    try:
        data = wc.DownloadData(url)
        if data is None or len(data) < 500:
            raise Exception(
                u"Server tra ve du lieu qua nho/rong (co the do sai URL, het quota, "
                u"hoac may tinh khong co ket noi Internet)."
            )
        DotNetFile.WriteAllBytes(path, data)
    finally:
        wc.Dispose()


def http_get_text(url):
    """Tai noi dung dang text (vi du JSON) - System.String tra ve tu WebClient
    duoc ca IronPython va CPython/pythonnet tu dong nhan dien nhu chuoi Python."""
    _ensure_tls12()
    wc = WebClient()
    try:
        # Khong dat Encoding thi WebClient giai ma bang codepage ANSI cua may
        # -> ten tieng Viet trong du lieu tra ve bi hong.
        try:
            wc.Encoding = DotNetEncoding.UTF8
        except Exception:
            pass
        return wc.DownloadString(url)
    finally:
        wc.Dispose()


def http_post_text(url, body, content_type="application/x-www-form-urlencoded"):
    """Gui POST dang form va nhan ve text. Dung cho Overpass API: cau truy van
    dai va nhieu ky tu dac biet nen POST an toan hon la nhet vao URL."""
    _ensure_tls12()
    wc = WebClient()
    try:
        try:
            wc.Encoding = DotNetEncoding.UTF8
        except Exception:
            pass
        wc.Headers.Add("Content-Type", content_type)
        wc.Headers.Add("User-Agent", "pyRevit-VN2000Map/1.0 (Revit site context tool)")
        return wc.UploadString(url, body)
    finally:
        wc.Dispose()


# ==============================================================================
# PHEP BIEN DOI TOA DO NOI BO REVIT  <->  TOA DO VN2000 (Shared Coordinates)
# ==============================================================================
def build_shared_transform(loc):
    """
    Do truc tiep phep bien doi affine giua he toa do NOI BO cua Revit va he
    Shared Coordinates (VN2000), bang cach lay mau 3 diem qua chinh API cua
    Revit. Cach nay dung cho MOI cach thiet lap (Acquire Coordinates, Relocate
    Project, hay dat goc 0,0 trung VN2000) va xu ly dung CA GOC XOAY True North
    - dieu ma phep doi truc thu cong khong lam duoc.
    """
    o = loc.GetProjectPosition(DB.XYZ(0.0, 0.0, 0.0))
    ux = loc.GetProjectPosition(DB.XYZ(1.0, 0.0, 0.0))
    uy = loc.GetProjectPosition(DB.XYZ(0.0, 1.0, 0.0))

    ax = (ux.EastWest - o.EastWest, ux.NorthSouth - o.NorthSouth)
    ay = (uy.EastWest - o.EastWest, uy.NorthSouth - o.NorthSouth)
    det = ax[0] * ay[1] - ax[1] * ay[0]
    if abs(det) < 1e-12:
        raise Exception(u"Khong doc duoc he Shared Coordinates cua du an (dinh thuc = 0).")

    return {
        "o": (o.EastWest, o.NorthSouth),
        "ax": ax,
        "ay": ay,
        "det": det,
        # goc xoay giua truc X noi bo va huong Dong that (radian)
        "angle_rad": math.atan2(ax[1], ax[0]),
    }


def internal_to_vn2000(tr, x_ft, y_ft):
    """Toa do noi bo (feet) -> VN2000 (Easting_m, Northing_m)."""
    e_ft = tr["o"][0] + x_ft * tr["ax"][0] + y_ft * tr["ay"][0]
    n_ft = tr["o"][1] + x_ft * tr["ax"][1] + y_ft * tr["ay"][1]
    return ft_to_m(e_ft), ft_to_m(n_ft)


def vn2000_to_internal(tr, e_m, n_m):
    """VN2000 (Easting_m, Northing_m) -> toa do noi bo (feet)."""
    de = m_to_ft(e_m) - tr["o"][0]
    dn = m_to_ft(n_m) - tr["o"][1]
    x = (de * tr["ay"][1] - dn * tr["ay"][0]) / tr["det"]
    y = (-de * tr["ax"][1] + dn * tr["ax"][0]) / tr["det"]
    return x, y


# ==============================================================================
# BAT & GHI LAI CANH BAO CUA REVIT (thay vi de hop thoai canh bao chan tien trinh)
# ==============================================================================
class WarningCatcher(DB.IFailuresPreprocessor):
    def __init__(self):
        self.messages = []

    def PreprocessFailures(self, failures_accessor):
        try:
            for f in failures_accessor.GetFailureMessages():
                try:
                    self.messages.append(f.GetDescriptionText())
                except Exception:
                    pass
                try:
                    if f.GetSeverity() == DB.FailureSeverity.Warning:
                        failures_accessor.DeleteWarning(f)
                except Exception:
                    pass
        except Exception:
            pass
        return DB.FailureProcessingResult.Continue


# ==============================================================================
# UI XAC NHAN / CAU HINH
# ==============================================================================
class VN2000MapWindow(forms.WPFWindow):
    def __init__(self, xaml_file, bbox_info):
        forms.WPFWindow.__init__(self, xaml_file)
        self.bbox_info = bbox_info
        self.confirmed = False
        self.result = {}

        self.lblBBoxInfo.Text = (
            u"Vung da chon (doc tu Shared Coordinates VN2000 cua du an):\n"
            u"  Easting (Y) : {:.2f}  ->  {:.2f} m   (rong {:.1f} m)\n"
            u"  Northing (X): {:.2f}  ->  {:.2f} m   (cao  {:.1f} m)"
        ).format(
            bbox_info["e_min"], bbox_info["e_max"], bbox_info["width_m"],
            bbox_info["n_min"], bbox_info["n_max"], bbox_info["height_m"],
        )

        self.txtCentralMeridian.Text = "105.75"
        self.txtK0.Text = "0.9999"
        self.txtPixelSize.Text = "0.3"
        self.txtDemSpacing.Text = "30"
        self.txtDemDataset.Text = "srtm30m"
        self.txtElevOffset.Text = "0"
        self.chkAutoLevel.IsChecked = True
        self.txtGoogleKey.Text = ""
        self.rbEsri.IsChecked = True

        # Dia hinh
        self.rbTopoNone.IsChecked = True
        self.txtFlatElev.Text = "0"
        self.chkDrapeImage.IsChecked = True

        # Nha 3D hien trang (bao canh)
        self.rbBldNone.IsChecked = True
        self.txtGeoJsonPath.Text = ""
        self.txtBldDefaultHeight.Text = "9"
        self.txtBldFloorHeight.Text = "3.3"
        self.txtBldBaseElev.Text = "0"
        self.txtBldMaxCount.Text = "1500"
        self.chkBldFollowTerrain.IsChecked = True
        self.chkGroupBuildings.IsChecked = True

        # Cat khuyet cong trinh
        # Hieu chinh vi tri
        self.chkDatumShift.IsChecked = True   # hau het du lieu VN can phep chuyen nay
        self.txtNudgeE.Text = "0"
        self.txtNudgeN.Text = "0"

        # Danh sach tinh/thanh -> tu dien kinh tuyen truc
        for name, _val in vn2000_utils.PROVINCE_MERIDIANS:
            self.cbProvince.Items.Add(name)
        self.cbProvince.SelectedIndex = 0
        self.cbProvince.SelectionChanged += self.OnProvinceChanged
        self.txtCentralMeridian.TextChanged += self.OnMeridianChanged
        self.chkDatumShift.Checked += self.OnMeridianChanged
        self.chkDatumShift.Unchecked += self.OnMeridianChanged

        self._update_latlon_preview()

    # ------------------------------------------------------------------
    # Xem truoc vi tri (lat/lon) de KIEM TRA TRUOC KHI TAI ANH
    # ------------------------------------------------------------------
    def _current_meridian(self):
        return vn2000_utils.parse_central_meridian(self.txtCentralMeridian.Text)

    def _center_latlon(self):
        cm = self._current_meridian()
        k0 = float(self.txtK0.Text.strip().replace(",", "."))
        e_c = (self.bbox_info["e_min"] + self.bbox_info["e_max"]) / 2.0
        n_c = (self.bbox_info["n_min"] + self.bbox_info["n_max"]) / 2.0
        lat, lon = vn2000_utils.tm_inverse(e_c, n_c, cm, k0=k0)
        if bool(self.chkDatumShift.IsChecked):
            lat, lon, _h = vn2000_utils.vn2000_to_wgs84_datum(lat, lon, 0.0)
        return lat, lon

    def _update_latlon_preview(self):
        try:
            lat, lon = self._center_latlon()
            self.lblLatLon.Text = (
                u"Tam vung da chon quy doi ra toa do dia ly:\n"
                u"  Vi do (lat) : {:.6f}\n"
                u"  Kinh do (lon): {:.6f}\n"
                u"=> Bam nut duoi de mo Google Maps kiem tra CO DUNG khu dat cua ban khong "
                u"TRUOC KHI tai anh."
            ).format(lat, lon)
        except Exception as e:
            self.lblLatLon.Text = u"Chua tinh duoc toa do: {}".format(e)

    def OnProvinceChanged(self, sender, args):
        try:
            idx = self.cbProvince.SelectedIndex
            if idx is None or idx < 0:
                return
            _name, val = vn2000_utils.PROVINCE_MERIDIANS[idx]
            if val is not None:
                self.txtCentralMeridian.Text = "{:g}".format(val)
        except Exception:
            pass

    def OnMeridianChanged(self, sender, args):
        self._update_latlon_preview()

    def btnCheckMap_Click(self, sender, args):
        try:
            lat, lon = self._center_latlon()
            url = "https://www.google.com/maps/@{:.7f},{:.7f},17z/data=!3m1!1e3".format(lat, lon)
            DotNetProcess.Start(url)
        except Exception as e:
            forms.alert(u"Khong mo duoc Google Maps:\n{}".format(e))

    def btnOK_Click(self, sender, args):
        try:
            cm = vn2000_utils.parse_central_meridian(self.txtCentralMeridian.Text)
            k0 = float(self.txtK0.Text.strip().replace(",", "."))
            pixel_size = float(self.txtPixelSize.Text.strip().replace(",", "."))
            use_google = bool(self.rbGoogle.IsChecked)
            google_key = self.txtGoogleKey.Text.strip()

            if self.rbTopoDem.IsChecked:
                topo_mode = "dem"
            elif self.rbTopoFlat.IsChecked:
                topo_mode = "flat"
            else:
                topo_mode = "none"
            flat_elev = float((self.txtFlatElev.Text.strip() or "0").replace(",", "."))
            drape_image = bool(self.chkDrapeImage.IsChecked)

            datum_shift = bool(self.chkDatumShift.IsChecked)
            nudge_e = float((self.txtNudgeE.Text.strip() or "0").replace(",", "."))
            nudge_n = float((self.txtNudgeN.Text.strip() or "0").replace(",", "."))

            dem_spacing = float(self.txtDemSpacing.Text.strip().replace(",", "."))
            dem_dataset = self.txtDemDataset.Text.strip() or "srtm30m"
            elev_offset = float((self.txtElevOffset.Text.strip() or "0").replace(",", "."))
            auto_level = bool(self.chkAutoLevel.IsChecked)

            if self.rbBldOsm.IsChecked:
                bld_mode = "osm"
            elif self.rbBldFile.IsChecked:
                bld_mode = "file"
            else:
                bld_mode = "none"
            bld_geojson = self.txtGeoJsonPath.Text.strip()
            bld_default_height = float(
                (self.txtBldDefaultHeight.Text.strip() or "9").replace(",", "."))
            bld_floor_height = float(
                (self.txtBldFloorHeight.Text.strip() or "3.3").replace(",", "."))
            bld_base_elev = float(
                (self.txtBldBaseElev.Text.strip() or "0").replace(",", "."))
            bld_max_count = int(float(
                (self.txtBldMaxCount.Text.strip() or "1500").replace(",", ".")))
            bld_follow_terrain = bool(self.chkBldFollowTerrain.IsChecked)
            bld_group = bool(self.chkGroupBuildings.IsChecked)
        except Exception as e:
            forms.alert(u"Du lieu nhap khong hop le:\n{}".format(e))
            return

        if use_google and not google_key:
            forms.alert(u"Ban da chon Google Static Maps nhung chua nhap API Key.")
            return

        if bld_mode == "file" and not bld_geojson:
            forms.alert(u"Ban da chon tao nha tu file GeoJSON nhung chua chon file.")
            return

        if bld_mode != "none" and (bld_default_height <= 0 or bld_floor_height <= 0):
            forms.alert(u"Chieu cao mac dinh va chieu cao 1 tang phai lon hon 0.")
            return

        if bld_mode != "none" and bld_max_count < 1:
            forms.alert(u"Gioi han so nha phai tu 1 tro len.")
            return

        if pixel_size <= 0:
            forms.alert(u"Do phan giai anh (m/pixel) phai lon hon 0.")
            return

        self.result = {
            "central_meridian": cm,
            "k0": k0,
            "pixel_size": pixel_size,
            "use_google": use_google,
            "google_key": google_key,
            "dem_spacing": max(dem_spacing, 5.0),
            "dem_dataset": dem_dataset,
            "elev_offset": elev_offset,
            "auto_level": auto_level,
            "topo_mode": topo_mode,
            "flat_elev": flat_elev,
            "drape_image": drape_image,
            "datum_shift": datum_shift,
            "nudge_e": nudge_e,
            "nudge_n": nudge_n,
            "bld_mode": bld_mode,
            "bld_geojson": bld_geojson,
            "bld_default_height": bld_default_height,
            "bld_floor_height": bld_floor_height,
            "bld_base_elev": bld_base_elev,
            "bld_max_count": bld_max_count,
            "bld_follow_terrain": bld_follow_terrain,
            "bld_group": bld_group,
        }
        self.confirmed = True
        self.Close()

    def btnBrowseGeoJson_Click(self, sender, args):
        try:
            path = forms.pick_file(
                files_filter="GeoJSON (*.geojson;*.json)|*.geojson;*.json|Tat ca (*.*)|*.*")
        except Exception:
            path = None
        if path:
            self.txtGeoJsonPath.Text = path
            self.rbBldFile.IsChecked = True

    def btnCancel_Click(self, sender, args):
        self.confirmed = False
        self.Close()


# ==============================================================================
# TAI ANH VE TINH
# ==============================================================================
def download_satellite_image(merc_bbox, center_lat, cfg):
    """
    Tai anh ve tinh theo khung Web Mercator (EPSG:3857).

    VI SAO DUNG WEB MERCATOR MA KHONG DUNG lat/long (EPSG:4326):
    Khi yeu cau anh theo bbox lat/long, ty le khung (do) va ty le anh (pixel)
    khong dong nhat, nen server SE TU CANH LAI bbox cho khop ty le anh -> vung
    anh tra ve KHAC vung da yeu cau -> anh dat vao Revit bi lech. Web Mercator
    la he met, cung he ma cac dich vu anh dung noi bo, nen khung yeu cau va
    khung tra ve trung khop.

    Tra ve: (image_path, actual_merc_bbox) - actual_merc_bbox la khung THUC TE
    cua anh tai ve, dung de dat anh dung vi tri trong Revit.
    """
    mx_min, my_min, mx_max, my_max = merc_bbox
    w_merc = mx_max - mx_min
    h_merc = my_max - my_min
    if w_merc <= 0 or h_merc <= 0:
        raise Exception(u"Khung toa do khong hop le.")

    # 1 met Mercator = cos(lat) met that tren mat dat
    cos_lat = max(math.cos(math.radians(center_lat)), 1e-6)
    ground_w_m = w_merc * cos_lat

    pixel_size = max(cfg["pixel_size"], 0.05)
    max_dim = 640 if cfg["use_google"] else 2048  # Google Static Maps gioi han 640px

    w_px = int(round(ground_w_m / pixel_size))
    w_px = max(min(w_px, max_dim), 64)
    h_px = int(round(w_px * h_merc / w_merc))
    h_px = max(min(h_px, max_dim), 64)
    # Neu chieu cao bi cham tran, tinh lai chieu rong de GIU DUNG ty le khung
    w_px = max(min(int(round(h_px * w_merc / h_merc)), max_dim), 64)

    tmp_dir = tempfile.gettempdir()
    image_path = os.path.join(tmp_dir, "vn2000map_{}.png".format(int(time.time())))

    if cfg["use_google"]:
        # Google Static Maps: dat anh theo tam + zoom, roi TU TINH khung thuc te
        # tu so pixel & zoom (khong dung tham so 'visible' vi Google se tu mo
        # rong vung hien thi -> khong biet chinh xac khung anh de dat vao Revit).
        cx = (mx_min + mx_max) / 2.0
        cy = (my_min + my_max) / 2.0
        c_lat, c_lon = vn2000_utils.webmercator_to_latlon(cx, cy)

        mpp_needed = max(w_merc / float(w_px), h_merc / float(h_px))
        zoom = int(math.floor(math.log(156543.03392804097 / mpp_needed, 2)))
        zoom = max(0, min(zoom, 21))
        mpp = 156543.03392804097 / (2 ** zoom)

        actual_bbox = (
            cx - w_px * mpp / 2.0, cy - h_px * mpp / 2.0,
            cx + w_px * mpp / 2.0, cy + h_px * mpp / 2.0,
        )
        url = (
            "https://maps.googleapis.com/maps/api/staticmap"
            "?center={:.7f},{:.7f}&zoom={}&size={}x{}&scale=2&maptype=satellite&key={}"
        ).format(c_lat, c_lon, zoom, w_px, h_px, cfg["google_key"])
    else:
        # Chinh nhe khung theo dung ty le pixel (so nguyen) de server khong phai
        # tu canh lai -> khung tra ve trung khop tuyet doi voi khung yeu cau.
        adj_h = w_merc * h_px / float(w_px)
        cy = (my_min + my_max) / 2.0
        my_min, my_max = cy - adj_h / 2.0, cy + adj_h / 2.0
        actual_bbox = (mx_min, my_min, mx_max, my_max)

        url = (
            "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export"
            "?bbox={:.4f},{:.4f},{:.4f},{:.4f}&bboxSR=3857&imageSR=3857"
            "&size={},{}&format=png32&f=image&transparent=false"
        ).format(mx_min, my_min, mx_max, my_max, w_px, h_px)

    try:
        http_download_to_file(url, image_path)
    except Exception as e:
        raise Exception(u"{}\nURL:\n{}".format(e, url))
    return image_path, actual_bbox


def _set_param(el, bip_names, lookup_names, value, as_int=False):
    """Gan gia tri cho tham so cua element, thu lan luot qua BuiltInParameter
    roi den ten tham so (ho tro ca Revit ban tieng Anh). Tra ve True neu gan duoc."""
    for n in bip_names:
        bip = getattr(DB.BuiltInParameter, n, None)
        if bip is None:
            continue
        try:
            p = el.get_Parameter(bip)
            if p is not None and not p.IsReadOnly:
                p.Set(int(value) if as_int else value)
                return True
        except Exception:
            pass
    for nm in lookup_names:
        try:
            p = el.LookupParameter(nm)
            if p is not None and not p.IsReadOnly:
                p.Set(int(value) if as_int else value)
                return True
        except Exception:
            pass
    return False


def _image_bbox_size(image_instance, view):
    """Doc kich thuoc & tam thuc te cua anh. Thu ca BoundingBox theo view lan
    theo mo hinh, vi anh la doi tuong rieng cua view nen mot trong hai cach
    co the tra ve None tuy phien ban Revit."""
    for target in (view, None):
        try:
            bb = image_instance.get_BoundingBox(target)
            if bb and (bb.Max.X - bb.Min.X) > 1e-9:
                return (bb.Max.X - bb.Min.X, bb.Max.Y - bb.Min.Y,
                        DB.XYZ((bb.Min.X + bb.Max.X) / 2.0, (bb.Min.Y + bb.Max.Y) / 2.0, 0.0))
        except Exception:
            continue
    return (0.0, 0.0, None)


def place_image(doc, view, image_path, center_pt, target_width_ft, target_height_ft,
                rotation_rad=0.0):
    """
    Tao ImageType + ImageInstance va dat DUNG KICH THUOC THAT theo vung da chon.

    LUU Y QUAN TRONG: Revit API KHONG co ham scale element chung
    (ElementTransformUtils khong ho tro Scale). Kich thuoc anh phai duoc dat
    bang chinh THAM SO Width/Height cua ImageInstance, neu khong anh se giu
    nguyen kich thuoc goc theo DPI (thuong chi ~0.5-1m) va gan nhu vo hinh
    tren mat bang tong the.
    """
    info = {
        "target_width_m": ft_to_m(target_width_ft),
        "actual_width_m": 0.0,
        "resized": False,
        "rotated_deg": 0.0,
        "center_method": u"",
        "center_error_m": None,
        "center_error_note": u"",
        "rotate_note": u"",
        "size_error_w_m": None,
        "size_error_h_m": None,
    }

    img_type_options = DB.ImageTypeOptions(image_path, False, DB.ImageTypeSource.Import)
    image_type = DB.ImageType.Create(doc, img_type_options)

    # QUAN TRONG: mac dinh Revit neo anh theo GOC DUOI-TRAI, khien anh bi day
    # sang phai va len tren nua chieu rong/cao. Phai chi dinh ro neo theo TAM.
    box_placement = getattr(DB, "BoxPlacement", None)
    placement_options = None
    if box_placement is not None:
        try:
            placement_options = DB.ImagePlacementOptions(center_pt, box_placement.Center)
        except Exception:
            placement_options = None
    if placement_options is None:
        placement_options = DB.ImagePlacementOptions()
        try:
            placement_options.Location = center_pt
        except Exception:
            pass
        if box_placement is not None:
            try:
                placement_options.PlacementPoint = box_placement.Center
            except Exception:
                pass

    image_instance = DB.ImageInstance.Create(doc, view, image_type.Id, placement_options)
    doc.Regenerate()

    # --- 1. Dat kich thuoc that ---
    # MO KHOA ty le truoc roi dat RO RANG CA rong LAN cao. Truoc day chi dat
    # chieu rong roi tin vao "Lock Proportions" voi dung sai 2% - tren canh 400m
    # thi 2% = 8m sai lech, qua long cho muc dich dat anh theo toa do that.
    _set_param(image_instance,
               ["RASTER_SYMBOL_LOCKPROPORTIONS"], [u"Lock Proportions", u"Khoa ty le"],
               0, as_int=True)

    ok_w = _set_param(image_instance,
                      ["RASTER_SYMBOL_WIDTH", "RASTER_SHEETWIDTH"],
                      [u"Width", u"Chieu rong"],
                      target_width_ft)
    ok_h = _set_param(image_instance,
                      ["RASTER_SYMBOL_HEIGHT", "RASTER_SHEETHEIGHT"],
                      [u"Height", u"Chieu cao"],
                      target_height_ft)
    doc.Regenerate()

    cur_w, cur_h, _ = _image_bbox_size(image_instance, view)
    if not ok_h and target_height_ft > 1e-6 and cur_h > 1e-6 \
            and abs(cur_h - target_height_ft) / target_height_ft > 0.001:
        # Khong dat duoc chieu cao truc tiep -> bat lai khoa ty le va dat theo rong
        _set_param(image_instance,
                   ["RASTER_SYMBOL_LOCKPROPORTIONS"], [u"Lock Proportions", u"Khoa ty le"],
                   1, as_int=True)
        _set_param(image_instance,
                   ["RASTER_SYMBOL_WIDTH", "RASTER_SHEETWIDTH"],
                   [u"Width", u"Chieu rong"],
                   target_width_ft)
        doc.Regenerate()
        cur_w, cur_h, _ = _image_bbox_size(image_instance, view)

    if cur_w > 1e-6:
        info["size_error_w_m"] = ft_to_m(abs(cur_w - target_width_ft))
    if cur_h > 1e-6:
        info["size_error_h_m"] = ft_to_m(abs(cur_h - target_height_ft))

    # --- 2. Xoay anh cho khop huong Bac cua LUOI VN2000 ---
    # Anh ve tinh huong theo Bac THAT (Web Mercator), con mo hinh theo Bac LUOI
    # VN2000. Hai huong nay lech nhau boi DO HOI TU KINH TUYEN (~0.3° o Ha Noi
    # voi kinh tuyen truc 105°). Bo qua goc nay => goc anh lech toi ~1.7m tren
    # vung 500m (tam van khop, cang ra bien cang lech).
    if abs(rotation_rad) > 1e-9:
        try:
            _, _, c_now = _image_bbox_size(image_instance, view)
            pivot = c_now if c_now is not None else center_pt
            axis = DB.Line.CreateBound(
                DB.XYZ(pivot.X, pivot.Y, center_pt.Z),
                DB.XYZ(pivot.X, pivot.Y, center_pt.Z + 1.0),
            )
            DB.ElementTransformUtils.RotateElement(doc, image_instance.Id, axis, rotation_rad)
            doc.Regenerate()

            # KIEM CHUNG: bbox cua hinh chu nhat da xoay phai lon hon kich thuoc goc
            bw, bh, _c = _image_bbox_size(image_instance, view)
            exp_bw = (target_width_ft * abs(math.cos(rotation_rad))
                      + target_height_ft * abs(math.sin(rotation_rad)))
            if bw > 1e-6 and abs(bw - exp_bw) / max(exp_bw, 1e-6) < 0.02:
                info["rotated_deg"] = math.degrees(rotation_rad)
            else:
                info["rotate_note"] = (
                    u"Da goi lenh xoay nhung ket qua do duoc khong khop "
                    u"(bbox {:.2f}m, ky vong {:.2f}m)".format(ft_to_m(bw), ft_to_m(exp_bw)))
        except Exception as e:
            info["rotate_note"] = u"Khong xoay duoc anh: {}".format(e)

    # --- 3. Dua anh ve dung tam vung da chon (lam SAU khi doi kich thuoc & xoay) ---
    cur_w, cur_h, actual_center = _image_bbox_size(image_instance, view)
    info["actual_width_m"] = ft_to_m(cur_w)
    info["resized"] = bool(ok_w and cur_w > 1e-6
                           and abs(cur_w - target_width_ft) / target_width_ft < 0.10)

    if actual_center is None:
        # Khong doc duoc BoundingBox -> gia dinh anh dang neo o goc DUOI-TRAI
        # va bu lai bang nua kich thuoc muc tieu (van con hon la de lech han).
        info["center_method"] = u"uoc luong (khong doc duoc BoundingBox)"
        fallback = DB.XYZ(-target_width_ft / 2.0, -target_height_ft / 2.0, 0.0)
        try:
            DB.ElementTransformUtils.MoveElement(doc, image_instance.Id, fallback)
            doc.Regenerate()
        except Exception as e:
            info["center_error_note"] = u"Khong di chuyen duoc anh: {}".format(e)
    else:
        info["center_method"] = u"can theo BoundingBox"
        move_vec = DB.XYZ(center_pt.X - actual_center.X, center_pt.Y - actual_center.Y, 0.0)
        if move_vec.GetLength() > 1e-6:
            try:
                DB.ElementTransformUtils.MoveElement(doc, image_instance.Id, move_vec)
                doc.Regenerate()
            except Exception as e:
                info["center_error_note"] = u"Khong di chuyen duoc anh: {}".format(e)

    # --- 4. Kiem tra lai sai lech tam con lai (de bao cao, khong im lang) ---
    _w2, _h2, c2 = _image_bbox_size(image_instance, view)
    if c2 is not None:
        info["center_error_m"] = ft_to_m(
            math.hypot(center_pt.X - c2.X, center_pt.Y - c2.Y))

    # --- 3. Bat hien thi category Raster Images trong view (neu dang bi tat) ---
    try:
        cat_id = DB.ElementId(DB.BuiltInCategory.OST_RasterImages)
        if view.GetCategoryHidden(cat_id):
            view.SetCategoryHidden(cat_id, False)
    except Exception:
        pass

    return image_instance, info



# ==============================================================================
# TAO MATERIAL TU ANH VE TINH & PHU LEN MAT TREN CUA TOPOSOLID
# ==============================================================================
FT_TO_INCH = 12.0


def _asset_prop_names(asset):
    """Liet ke ten tat ca thuoc tinh cua mot Asset (de do tim khi ten chuan sai)."""
    names = []
    try:
        for i in range(asset.Size):
            try:
                names.append(asset.Get(i).Name)
            except Exception:
                continue
    except Exception:
        pass
    return names


def _find_prop(asset, candidates, keyword=None):
    """Tim thuoc tinh theo danh sach ten uu tien, neu khong co thi do tim theo tu khoa."""
    for nm in candidates:
        try:
            p = asset.FindByName(nm)
            if p is not None:
                return p, nm
        except Exception:
            continue
    if keyword:
        for nm in _asset_prop_names(asset):
            if keyword.lower() in nm.lower():
                try:
                    p = asset.FindByName(nm)
                    if p is not None:
                        return p, nm
                except Exception:
                    continue
    return None, None


def _configure_bitmap(bitmap_node, image_path, width_ft, height_ft, origin_ft, log):
    """
    Cau hinh node UnifiedBitmap cho dung TY LE THAT.

    HAI DIEM RAT QUAN TRONG (da kiem chung tu tai lieu Revit API):
      1. Duong dan anh PHAI duoc gan TRUOC. Neu asset chua tro toi mot file anh
         hop le, Revit se TU CHOI moi gia tri scale
         ("The input value is invalid for this AssetPropertyDistance property").
      2. AssetPropertyDistance dung don vi INCH, KHONG phai feet
         -> truyen feet se cho texture nho di dung 12 lan.
    """
    # 1. Duong dan anh (bat buoc lam truoc)
    path_prop, _nm = _find_prop(
        bitmap_node, ["unifiedbitmap_Bitmap", "UnifiedBitmap_Bitmap"], keyword="bitmap")
    if path_prop is not None:
        try:
            path_prop.Value = image_path
            log.append(u"duong dan anh: OK")
        except Exception as e:
            log.append(u"duong dan anh: LOI ({})".format(e))
    else:
        log.append(u"duong dan anh: KHONG TIM THAY thuoc tinh")

    # 2. Ty le that (inch)
    scale_targets = [
        (["texture_RealWorldScaleX", "unifiedbitmap_RealWorldScaleX"], width_ft * FT_TO_INCH, "scalex"),
        (["texture_RealWorldScaleY", "unifiedbitmap_RealWorldScaleY"], height_ft * FT_TO_INCH, "scaley"),
    ]
    for names, val_inch, kw in scale_targets:
        p, used = _find_prop(bitmap_node, names, keyword=kw)
        if p is None:
            log.append(u"{}: KHONG TIM THAY".format(names[0]))
            continue
        try:
            p.Value = val_inch
            log.append(u"{} = {:.1f} inch (~{:.1f} m)".format(
                used, val_inch, ft_to_m(val_inch / FT_TO_INCH)))
        except Exception as e:
            log.append(u"{}: LOI ({})".format(used, e))

    # 3. Dich texture cho khop vi tri khu dat (goc duoi-trai cua anh)
    offset_targets = [
        (["texture_RealWorldOffsetX"], origin_ft[0] * FT_TO_INCH),
        (["texture_RealWorldOffsetY"], origin_ft[1] * FT_TO_INCH),
    ]
    for names, val_inch in offset_targets:
        p, used = _find_prop(bitmap_node, names)
        if p is not None:
            try:
                p.Value = val_inch
            except Exception:
                pass

    # 4. Khong lap texture them lan nao
    for nm in ("texture_UScale", "texture_VScale"):
        p, _u = _find_prop(bitmap_node, [nm])
        if p is not None:
            try:
                p.Value = 1.0
            except Exception:
                pass


def create_image_material(doc, image_path, name, width_ft, height_ft, origin_ft=(0.0, 0.0),
                          log=None):
    """Tao Material voi texture la anh ve tinh (theo dung cach tool 'Load PBR'
    trong extension nay dang dung). Tra ve Material hoac None."""
    # LUU Y NAMESPACE: AppearanceAssetElement nam trong Autodesk.Revit.DB,
    # CHI CO AppearanceAssetEditScope / AssetType moi nam trong ...DB.Visual.
    from Autodesk.Revit.DB.Visual import AppearanceAssetEditScope, AssetType

    if log is None:
        log = []

    base_name = name
    idx = 1
    existing = set()
    for m in DB.FilteredElementCollector(doc).OfClass(DB.Material):
        try:
            existing.add(m.Name)
        except Exception:
            pass
    while name in existing:
        idx += 1
        name = "{} {}".format(base_name, idx)

    template = None
    for asset in doc.Application.GetAssets(AssetType.Appearance):
        if asset.Name == "Generic":
            template = asset
            break
    if template is None:
        return None

    mat = doc.GetElement(DB.Material.Create(doc, name))
    asset_elem = DB.AppearanceAssetElement.Create(doc, name + "_Appearance", template)
    mat.AppearanceAssetId = asset_elem.Id

    # Dung dung mau "with ... as scope" nhu tool Load PBR trong extension nay
    with AppearanceAssetEditScope(doc) as scope:
        editable = scope.Start(asset_elem.Id)
        prop = editable.FindByName("generic_diffuse")
        if prop is not None:
            if prop.NumberOfConnectedProperties == 0:
                try:
                    prop.AddConnectedAsset("UnifiedBitmap")
                except Exception:
                    pass
            bitmap_node = prop.GetConnectedProperty(0)
            if bitmap_node is not None:
                _configure_bitmap(bitmap_node, image_path, width_ft, height_ft, origin_ft, log)
            else:
                log.append(u"khong lay duoc node UnifiedBitmap")
        else:
            log.append(u"khong tim thay o generic_diffuse")
        scope.Commit(True)
    try:
        mat.UseRenderAppearanceForShading = True
    except Exception:
        pass
    return mat


def _iter_solids(geo_element):
    """Duyet solid trong GeometryElement, ke ca solid nam trong GeometryInstance."""
    for gobj in geo_element:
        if isinstance(gobj, DB.Solid):
            if gobj.Faces.Size > 0:
                yield gobj
        elif isinstance(gobj, DB.GeometryInstance):
            try:
                for sub in gobj.GetInstanceGeometry():
                    if isinstance(sub, DB.Solid) and sub.Faces.Size > 0:
                        yield sub
            except Exception:
                continue


def paint_top_face(doc, element, material_id, max_faces=8000):
    """
    Paint material len TOAN BO cac mat huong len cua khoi (Toposolid).

    VI SAO PHAI PAINT NHIEU MAT:
    Toposolid PHANG chi co MOT mat tren duy nhat, nhung Toposolid da uon theo
    dia hinh DEM bi chia thanh HANG TRAM mat tam giac. Neu chi paint mat co
    dien tich lon nhat (cach lam cu) thi chi 1 tam giac nho co texture -> nhin
    nhu khong co anh gi ca.

    Nguong normal.Z > 0.1 (thay vi 0.5) de khong bo sot cac tam giac doc dung
    o suon doc; mat day co normal.Z = -1 va mat ben co normal.Z ~ 0 nen khong
    bi dinh vao.

    Tra ve: (so mat da paint, tong so mat huong len)
    """
    opts = DB.Options()
    opts.ComputeReferences = True
    opts.DetailLevel = DB.ViewDetailLevel.Fine

    up_faces = []
    try:
        geo = element.get_Geometry(opts)
        if geo is None:
            return 0, 0
        for solid in _iter_solids(geo):
            for face in solid.Faces:
                try:
                    bbox_uv = face.GetBoundingBox()
                    uv_mid = DB.UV(
                        (bbox_uv.Min.U + bbox_uv.Max.U) / 2.0,
                        (bbox_uv.Min.V + bbox_uv.Max.V) / 2.0,
                    )
                    normal = face.ComputeNormal(uv_mid)
                except Exception:
                    try:
                        normal = face.ComputeNormal(DB.UV(0.5, 0.5))
                    except Exception:
                        continue
                if normal.Z > 0.1:
                    up_faces.append(face)
    except Exception:
        return 0, 0

    painted = 0
    for face in up_faces[:max_faces]:
        try:
            doc.Paint(element.Id, face, material_id)
            painted += 1
        except Exception:
            continue
    return painted, len(up_faces)


# ==============================================================================
# TAI DEM & TAO TOPOSOLID
# ==============================================================================
def build_flat_points(x_min, x_max, y_min, y_max, elev_m):
    """Luoi 3x3 diem o cung mot cao do -> Toposolid phang."""
    z_ft = m_to_ft(elev_m)
    pts = List[DB.XYZ]()
    for i in range(3):
        ix = x_min + (x_max - x_min) * (i / 2.0)
        for j in range(3):
            iy = y_min + (y_max - y_min) * (j / 2.0)
            pts.Add(DB.XYZ(ix, iy, z_ft))
    return pts



def build_dem_points(x_min, x_max, y_min, y_max, base_z, tr, cfg):
    spacing_ft = m_to_ft(cfg["dem_spacing"])
    nx = max(int(round((x_max - x_min) / spacing_ft)) + 1, 2)
    ny = max(int(round((y_max - y_min) / spacing_ft)) + 1, 2)

    # Gioi han so diem de khong vuot qua han muc mien phi cua OpenTopoData
    # (mac dinh: toi da 1000 truy van/ngay, 100 diem/lan goi).
    max_points = 400
    while nx * ny > max_points and nx > 2 and ny > 2:
        nx = max(int(nx * 0.85), 2)
        ny = max(int(ny * 0.85), 2)

    grid = []  # [internal_x, internal_y, lat, lon, elevation_m]
    for i in range(nx):
        ix = x_min + (x_max - x_min) * (float(i) / (nx - 1)) if nx > 1 else x_min
        for j in range(ny):
            iy = y_min + (y_max - y_min) * (float(j) / (ny - 1)) if ny > 1 else y_min
            e_m, n_m = internal_to_vn2000(tr, ix, iy)
            lat, lon = vn2000_utils.tm_inverse(e_m, n_m, cfg["central_meridian"], k0=cfg["k0"])
            grid.append([ix, iy, lat, lon, None])

    dataset = cfg["dem_dataset"]
    batch_size = 100
    for start in range(0, len(grid), batch_size):
        batch = grid[start:start + batch_size]
        locs = "|".join("{:.7f},{:.7f}".format(g[2], g[3]) for g in batch)
        url = "https://api.opentopodata.org/v1/{}?locations={}".format(dataset, locs)
        text = http_get_text(url)
        data = json.loads(text)
        if data.get("status") != "OK":
            raise Exception(u"OpenTopoData tra ve loi: {}".format(data.get("error", data.get("status"))))
        results = data.get("results", [])
        for g, r in zip(batch, results):
            g[4] = r.get("elevation")
        if start + batch_size < len(grid):
            time.sleep(1.1)  # ton trong gioi han rate-limit (1 request/giay) cua server mien phi

    pts = List[DB.XYZ]()
    for ix, iy, lat, lon, elev_m in grid:
        if elev_m is None:
            continue
        z_ft = m_to_ft(elev_m + cfg.get("elev_offset", 0.0))
        pts.Add(DB.XYZ(ix, iy, z_ft))

    if pts.Count < 4:
        raise Exception(u"Khong du diem do cao hop le tra ve tu DEM de dung Toposolid.")
    return pts


def _type_thickness_ft(topo_type):
    """Do day tong cua ToposolidType (feet). Day chinh la thong so quyet dinh
    loi 'The Floor or Roof or Toposolid is too thin for its given type'."""
    try:
        cs = topo_type.GetCompoundStructure()
        if cs:
            return cs.GetWidth()
    except Exception:
        pass
    try:
        p = topo_type.get_Parameter(DB.BuiltInParameter.FLOOR_ATTR_DEFAULT_THICKNESS_PARAM)
        if p:
            return p.AsDouble()
    except Exception:
        pass
    return 0.0


def create_toposolid(doc, pts_list, cfg):
    """
    Tao Toposolid tu danh sach diem co cao do that.

    NGUYEN NHAN LOI 'too thin for its given type':
    Toposolid duoc tao tren mot Level; Revit "keo" cac dinh be mat len theo cao
    do diem, nhung khoi van phai giu du chieu day cua Type. Neu Level goc nam
    QUA GAN (hoac cao hon) cao do diem thap nhat, khoi bi mong hon do day Type
    -> Revit bao loi va bo qua buoc Slab Shape Edit (dia hinh ra phang li).

    CACH XU LY O DAY:
      1. Uu tien chon ToposolidType MONG NHAT co trong du an.
      2. Chon Level co cao do <= (diem thap nhat - do day Type - le an toan).
      3. Neu khong co Level nao du thap: tuy chon tu tao 1 Level phu rieng cho
         dia hinh (chkAutoLevel), hoac dung Level thap nhat va bao ro cho nguoi dung.
      4. Sau khi tao, kiem tra lai bien do cao do thuc te cua khoi de biet buoc
         shape edit co thanh cong hay khong.

    Tra ve: (toposolid, info_dict)
    """
    if not hasattr(DB, "Toposolid"):
        raise Exception(u"Phien ban Revit nay chua ho tro Toposolid (can Revit 2024 tro len).")

    topo_types = list(DB.FilteredElementCollector(doc).OfClass(DB.ToposolidType).ToElements())
    if not topo_types:
        raise Exception(u"Khong tim thay ToposolidType nao trong du an.")

    typed = [(t, _type_thickness_ft(t)) for t in topo_types]
    typed.sort(key=lambda x: x[1])  # mong nhat truoc
    topo_type, thickness_ft = typed[0]

    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements())
    if not levels:
        raise Exception(u"Khong tim thay Level nao trong du an.")
    levels.sort(key=lambda lv: lv.Elevation)

    z_vals = [p.Z for p in pts_list]
    min_z, max_z = min(z_vals), max(z_vals)
    margin_ft = m_to_ft(0.5)
    target_elev = min_z - thickness_ft - margin_ft

    info = {
        "thickness_m": ft_to_m(thickness_ft),
        "min_elev_m": ft_to_m(min_z),
        "max_elev_m": ft_to_m(max_z),
        "level_created": False,
        "level_elev_m": 0.0,
        "shaped_ok": True,
    }

    candidates = [lv for lv in levels if lv.Elevation <= target_elev]
    if candidates:
        chosen_level = candidates[-1]
    elif cfg.get("auto_level", True):
        chosen_level = DB.Level.Create(doc, target_elev)
        try:
            chosen_level.Name = "VN2000 Map - Terrain Base"
        except Exception:
            pass  # ten da ton tai - khong quan trong
        info["level_created"] = True
        doc.Regenerate()
    else:
        chosen_level = levels[0]

    info["level_elev_m"] = ft_to_m(chosen_level.Elevation)

    toposolid = DB.Toposolid.Create(doc, pts_list, topo_type.Id, chosen_level.Id)

    # Kiem tra buoc shape edit co thuc su an theo dia hinh hay khong
    try:
        doc.Regenerate()
        bb = toposolid.get_BoundingBox(None)
        if bb:
            actual_range = bb.Max.Z - bb.Min.Z
            expected_range = max_z - min_z
            if expected_range > m_to_ft(1.0):
                info["shaped_ok"] = actual_range >= (expected_range * 0.5)
    except Exception:
        pass

    return toposolid, info


# ==============================================================================
# NHA 3D HIEN TRANG (BAO CANH) - tai footprint + chieu cao roi extrude thanh khoi
# ==============================================================================
# Cac khoa chua chieu cao thuong gap trong du lieu OSM / GeoJSON
OSM_HEIGHT_TAGS = ("height", "building:height", "est_height", "building:height:m")
OSM_LEVEL_TAGS = ("building:levels", "building:levels:aboveground", "levels")
GJ_HEIGHT_FIELDS = ("height", "height_m", "Height", "HEIGHT", "chieu_cao", "hgt",
                    "mean_height", "_mean", "MEAN")
GJ_LEVEL_FIELDS = ("building:levels", "levels", "building_levels", "so_tang", "num_floors")

# Cac may chu Overpass mien phi (thu lan luot neu may dau qua tai)
OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.osm.ch/api/interpreter",
)

BUILDING_TAG = u"VN2000 Map - Nha hien trang"


def _parse_number(value):
    """Doc so tu gia tri co the la so, hoac chuoi co kem don vi ('12', '12.5 m').
    Tra ve None neu khong doc duoc so nao."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = u"{}".format(value).strip().replace(",", ".")
    m = re.match(r"^[-+]?\d*\.?\d+", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def resolve_building_height_m(props, cfg, height_keys, level_keys):
    """Uu tien chieu cao that; neu khong co thi quy doi tu so tang; cuoi cung
    dung gia tri mac dinh nguoi dung nhap."""
    for k in height_keys:
        v = _parse_number(props.get(k))
        if v is not None and v > 0:
            return v
    for k in level_keys:
        v = _parse_number(props.get(k))
        if v is not None and v > 0:
            return v * cfg["bld_floor_height"]
    return cfg["bld_default_height"]


def _ring_from_geometry(geom_list):
    """[{lat,lon},...] (Overpass 'out geom') -> [(lat, lon), ...]"""
    ring = []
    for p in geom_list or []:
        try:
            la = p.get("lat")
            lo = p.get("lon")
        except AttributeError:
            continue
        if la is None or lo is None:
            continue
        ring.append((float(la), float(lo)))
    return ring


def _is_closed_ring(ring, tol=1e-9):
    return (len(ring) >= 4
            and abs(ring[0][0] - ring[-1][0]) < tol
            and abs(ring[0][1] - ring[-1][1]) < tol)


def parse_overpass_buildings(data, cfg):
    """Doc ket qua Overpass (out geom) -> danh sach {ring, height_m, name}.

    ring luu dang [(lat, lon), ...] theo dung thu tu (a=lat/Northing,
    b=lon/Easting) ma create_context_buildings() mong doi.
    """
    buildings = []
    for el in data.get("elements", []) or []:
        tags = el.get("tags") or {}
        etype = el.get("type")
        rings = []

        if etype == "way":
            ring = _ring_from_geometry(el.get("geometry"))
            if _is_closed_ring(ring):
                rings.append(ring)
        elif etype == "relation":
            # Chi lay cac way vong ngoai VA da khep kin. Cac relation
            # multipolygon co vong ngoai bi cat thanh nhieu doan roi se bi bo
            # qua - chap nhan duoc voi muc dich bao canh (rat it gap).
            for mem in el.get("members") or []:
                if mem.get("role") != "outer":
                    continue
                ring = _ring_from_geometry(mem.get("geometry"))
                if _is_closed_ring(ring):
                    rings.append(ring)

        if not rings:
            continue

        height_m = resolve_building_height_m(tags, cfg, OSM_HEIGHT_TAGS, OSM_LEVEL_TAGS)
        name = tags.get("name") or tags.get("addr:housename") or tags.get("addr:housenumber")
        for ring in rings:
            buildings.append({"ring": ring, "height_m": height_m, "name": name})
    return buildings


def download_osm_buildings(lat_min, lon_min, lat_max, lon_max, cfg):
    """Tai toan bo cong trinh nam trong khung lat/lon da chon tu OpenStreetMap."""
    bbox = "{:.7f},{:.7f},{:.7f},{:.7f}".format(lat_min, lon_min, lat_max, lon_max)
    query = (
        "[out:json][timeout:90];"
        "("
        "way[\"building\"]({0});"
        "relation[\"building\"]({0});"
        ");"
        "out geom;"
    ).format(bbox)

    encoded = Uri.EscapeDataString(query)
    last_err = None
    raw = None
    for url in OVERPASS_ENDPOINTS:
        # Thu POST truoc (cach cac client Overpass hay dung), neu may chu tu choi
        # thi lui ve GET - dang duoc ghi ro trong tai lieu Overpass API.
        for attempt in ("post", "get"):
            try:
                if attempt == "post":
                    raw = http_post_text(url, "data=" + encoded)
                else:
                    raw = http_get_text("{}?data={}".format(url, encoded))
                break
            except Exception as e:
                last_err = e
                raw = None
                continue
        if raw is not None:
            break
        # May chu nay tu choi ca hai cach - nghi mot chut roi doi may khac
        # (Overpass tra ma 429 khi bi goi qua day).
        time.sleep(1.0)

    if raw is None:
        raise Exception(
            u"Khong tai duoc du lieu nha tu OpenStreetMap (da thu {} may chu). "
            u"Loi cuoi: {}".format(len(OVERPASS_ENDPOINTS), last_err)
        )

    # Phan tich nam NGOAI vong thu lai mang: loi doc du lieu phai bao dung la
    # loi du lieu, khong bao nham thanh loi ket noi.
    try:
        data = json.loads(raw)
    except Exception as e:
        raise Exception(
            u"May chu OpenStreetMap tra ve du lieu khong doc duoc ({}). "
            u"Thu chay lai sau vai phut.".format(e))
    return parse_overpass_buildings(data, cfg)


def load_geojson_buildings(path, cfg):
    """Doc file GeoJSON -> (danh sach nha, projected).

    projected = True nghia la toa do trong file KHONG phai lat/lon ma la toa do
    chieu (VN2000 Easting/Northing, met) - nhan dien bang do lon gia tri.
    Ring luon duoc luu dang [(a, b), ...] voi a = lat hoac Northing,
    b = lon hoac Easting (dung thu tu ma create_context_buildings mong doi).
    """
    if not path or not os.path.isfile(path):
        raise Exception(u"Khong tim thay file GeoJSON: {}".format(path))

    # utf-8-sig: tu dong bo BOM ma QGIS/ArcGIS/Notepad tren Windows hay them vao
    f = codecs.open(path, "r", "utf-8-sig")
    try:
        gj = json.load(f)
    finally:
        f.close()

    feats = gj if isinstance(gj, list) else (gj.get("features") or [])
    if not feats:
        raise Exception(u"File GeoJSON khong co feature nao.")

    # Nhan dien he toa do tu diem dau tien doc duoc
    projected = False
    for feat in feats:
        geom = (feat.get("geometry") or {}) if isinstance(feat, dict) else {}
        coords = geom.get("coordinates")
        gtype = geom.get("type")
        pt = None
        if gtype == "Polygon" and coords and coords[0]:
            pt = coords[0][0]
        elif gtype == "MultiPolygon" and coords and coords[0] and coords[0][0]:
            pt = coords[0][0][0]
        if pt and len(pt) >= 2:
            if abs(float(pt[0])) > 180.0 or abs(float(pt[1])) > 90.0:
                projected = True
            break

    buildings = []
    for feat in feats:
        if not isinstance(feat, dict):
            continue
        geom = feat.get("geometry") or {}
        props = feat.get("properties") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates")

        if gtype == "Polygon":
            polys = [coords]
        elif gtype == "MultiPolygon":
            polys = coords or []
        else:
            continue

        height_m = resolve_building_height_m(props, cfg, GJ_HEIGHT_FIELDS, GJ_LEVEL_FIELDS)
        name = props.get("name") or props.get("id")
        base_m = _parse_number(props.get("base_elevation"))

        for poly in polys:
            if not poly or not poly[0]:
                continue
            ring = []
            for pt in poly[0]:
                if not pt or len(pt) < 2:
                    continue
                # GeoJSON luu [x, y] = [lon, lat] (hoac [Easting, Northing])
                ring.append((float(pt[1]), float(pt[0])))
            if len(ring) < 3:
                continue
            buildings.append({
                "ring": ring,
                "height_m": height_m,
                "name": name,
                "base_m": base_m,
            })

    if not buildings:
        raise Exception(u"Khong doc duoc footprint hop le nao trong file GeoJSON.")
    return buildings, projected


def _signed_area_2d(pts):
    area = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return area * 0.5


def latlon_to_internal_xy(lat, lon, tr, cfg):
    """WGS84 (lat, lon) -> toa do noi bo Revit (feet).
    Di dung duong nguoc lai voi buoc dat anh ve tinh: WGS84 -> (datum) VN2000
    -> (nudge) -> noi bo, nen nha luon khop tuyet doi voi anh va dia hinh."""
    la, lo = lat, lon
    if cfg["datum_shift"]:
        la, lo, _h = vn2000_utils.wgs84_to_vn2000_datum(la, lo, 0.0)
    e_m, n_m = vn2000_utils.tm_forward(la, lo, cfg["central_meridian"], k0=cfg["k0"])
    return vn2000_to_internal(tr, e_m + cfg["nudge_e"], n_m + cfg["nudge_n"])


def make_base_z_resolver(cfg, dem_points, plane_z=0.0):
    """Tra ve ham tinh cao do chan nha (feet, toa do noi bo).

    Quy tac:
      - Neu co dia hinh (DEM hoac phang) VA nguoi dung chon bam theo dia hinh:
        lay cao do cua diem luoi GAN NHAT - khong ton them truy van mang.
      - Neu khong: dat tren dung mat phang cua mat bang dang mo (plane_z, cung
        cao do voi anh ve tinh vua dat) cong them do dich nguoi dung nhap.
        Nho vay nha - anh - dia hinh luon nam cung mot mat chuan.
    """
    fixed_z = plane_z + m_to_ft(cfg["bld_base_elev"])

    if cfg["bld_follow_terrain"] and dem_points is not None:
        grid = [(p.X, p.Y, p.Z) for p in dem_points]
        if grid:
            def _nearest(cx, cy):
                best_z = None
                best_d = None
                for gx, gy, gz in grid:
                    d = (gx - cx) * (gx - cx) + (gy - cy) * (gy - cy)
                    if best_d is None or d < best_d:
                        best_d = d
                        best_z = gz
                return best_z if best_z is not None else fixed_z

            def _resolver(ring_xy, base_m):
                cx = sum(p[0] for p in ring_xy) / float(len(ring_xy))
                cy = sum(p[1] for p in ring_xy) / float(len(ring_xy))
                z = _nearest(cx, cy)
                if base_m is not None:
                    z += m_to_ft(base_m)
                return z

            return _resolver

    def _flat(ring_xy, base_m):
        return fixed_z + (m_to_ft(base_m) if base_m is not None else 0.0)

    return _flat


def create_context_buildings(doc, buildings, tr, cfg, base_z_resolver, projected=False):
    """Tao cac khoi hop DirectShape tu danh sach footprint.

    Moi phan tu buildings: {"ring": [(a, b), ...], "height_m": float,
    "name": str hoac None, "base_m": float hoac None} voi
        a = lat (hoac Northing neu projected=True)
        b = lon (hoac Easting  neu projected=True)

    Tra ve (danh sach ElementId da tao, so footprint bi bo qua, so khoi da gan
    duoc tham so Comments de loc lai theo nhom).
    """
    created_ids = []
    skipped = 0
    tagged = 0

    try:
        tol = doc.Application.ShortCurveTolerance * 1.5
    except Exception:
        tol = 0.005  # feet

    cat_id = DB.ElementId(DB.BuiltInCategory.OST_GenericModel)

    for b in buildings:
        try:
            pts_xy = []
            for (a, c) in b["ring"]:
                if projected:
                    # a = Northing, c = Easting (met, VN2000)
                    ix, iy = vn2000_to_internal(tr, c + cfg["nudge_e"], a + cfg["nudge_n"])
                else:
                    ix, iy = latlon_to_internal_xy(a, c, tr, cfg)
                pts_xy.append((ix, iy))

            # Bo cac diem trung/qua gan nhau (Revit khong nhan doan thang qua ngan)
            cleaned = []
            for p in pts_xy:
                if cleaned and math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) < tol:
                    continue
                cleaned.append(p)
            while (len(cleaned) > 2
                   and math.hypot(cleaned[0][0] - cleaned[-1][0],
                                  cleaned[0][1] - cleaned[-1][1]) < tol):
                cleaned.pop()
            if len(cleaned) < 3:
                skipped += 1
                continue

            # Vong phai nguoc chieu kim dong ho khi nhin tu tren xuong de extrude len +Z
            if _signed_area_2d(cleaned) < 0:
                cleaned.reverse()

            z0 = base_z_resolver(cleaned, b.get("base_m"))
            height_ft = m_to_ft(max(float(b.get("height_m") or 0.0), 0.5))

            loop = DB.CurveLoop()
            n = len(cleaned)
            for i in range(n):
                p1 = DB.XYZ(cleaned[i][0], cleaned[i][1], z0)
                p2 = DB.XYZ(cleaned[(i + 1) % n][0], cleaned[(i + 1) % n][1], z0)
                loop.Append(DB.Line.CreateBound(p1, p2))

            loops = List[DB.CurveLoop]()
            loops.Add(loop)
            solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(
                loops, DB.XYZ.BasisZ, height_ft)

            ds = DB.DirectShape.CreateElement(doc, cat_id)
            try:
                geos = List[DB.GeometryObject]()
                geos.Add(solid)
                ds.SetShape(geos)
            except Exception:
                # Tranh de lai element rong vo hinh trong model
                try:
                    doc.Delete(ds.Id)
                except Exception:
                    pass
                raise

            # Ghi nhan de sau nay loc/chon lai duoc ca nhom (ke ca khi Group that bai)
            try:
                p = ds.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                if p is not None and not p.IsReadOnly and p.Set(BUILDING_TAG):
                    tagged += 1
            except Exception:
                pass

            created_ids.append(ds.Id)
        except Exception:
            # Footprint loi (tu cat, qua nho, toa do hong...) - bo qua rieng nha do
            skipped += 1

    return created_ids, skipped, tagged


def group_context_buildings(doc, element_ids, base_name):
    """Gop cac khoi nha vao MOT Group va dat ten. Tra ve (group, ten da dat)."""
    ids = List[DB.ElementId]()
    for eid in element_ids:
        ids.Add(eid)

    group = doc.Create.NewGroup(ids)

    name_used = None
    try:
        gtype = group.GroupType
        if gtype is not None:
            for i in range(1, 50):
                candidate = base_name if i == 1 else u"{} {}".format(base_name, i)
                try:
                    gtype.Name = candidate
                    name_used = candidate
                    break
                except Exception:
                    continue
    except Exception:
        pass

    return group, name_used


# ==============================================================================
# MAIN
# ==============================================================================
def main():
    active_view = doc.ActiveView

    if not isinstance(active_view, DB.ViewPlan):
        proceed = forms.alert(
            u"Khuyen nghi mo mot mat bang (vi du: mat bang Site) truoc khi chay cong cu nay.\n"
            u"Ban co muon tiep tuc voi view hien tai khong?",
            yes=True, no=True,
        )
        if proceed is not True:
            return

    loc = doc.ActiveProjectLocation
    if not loc:
        forms.alert(u"Khong tim thay ActiveProjectLocation trong du an.", exitscript=True)
        return

    # --- 1. Chon vung chu nhat tren mat bang ---
    try:
        picked = uidoc.Selection.PickBox(
            PickBoxStyle.Directional,
            u"Ke mot hinh chu nhat de chon vung can lay anh ve tinh (va dia hinh) theo VN2000",
        )
    except Exception:
        return  # nguoi dung bam ESC / huy chon

    min_pt, max_pt = picked.Min, picked.Max
    x_min, x_max = min(min_pt.X, max_pt.X), max(min_pt.X, max_pt.X)
    y_min, y_max = min(min_pt.Y, max_pt.Y), max(min_pt.Y, max_pt.Y)

    base_z = 0.0
    try:
        gen_level = active_view.GenLevel
        if gen_level:
            base_z = gen_level.Elevation
    except Exception:
        pass

    corners_internal = [
        DB.XYZ(x_min, y_min, base_z),
        DB.XYZ(x_max, y_min, base_z),
        DB.XYZ(x_max, y_max, base_z),
        DB.XYZ(x_min, y_max, base_z),
    ]

    # --- 2. Doc toa do VN2000 that cua 4 goc qua Shared Coordinates hien tai ---
    try:
        tr = build_shared_transform(loc)
    except Exception as e:
        forms.alert(u"{}".format(e), exitscript=True)
        return

    en_points = [internal_to_vn2000(tr, pt.X, pt.Y) for pt in corners_internal]

    e_vals = [p[0] for p in en_points]
    n_vals = [p[1] for p in en_points]
    bbox_info = {
        "e_min": min(e_vals), "e_max": max(e_vals),
        "n_min": min(n_vals), "n_max": max(n_vals),
        "width_m": max(e_vals) - min(e_vals),
        "height_m": max(n_vals) - min(n_vals),
    }
    if bbox_info["width_m"] < 1.0 or bbox_info["height_m"] < 1.0:
        forms.alert(u"Vung ban chon qua nho (< 1m). Vui long chon lai vung rong hon.", exitscript=True)
        return

    # --- 3. Hop thoai xac nhan / cau hinh ---
    xaml_path = os.path.join(os.path.dirname(__file__), "ui.xaml")
    win = VN2000MapWindow(xaml_path, bbox_info)
    win.ShowDialog()
    if not win.confirmed:
        return
    cfg = win.result

    # --- 4. VN2000 -> lat/lon -> Web Mercator (he ma dich vu anh dung) ---
    latlon_corners = []
    for (e_m, n_m) in en_points:
        la, lo = vn2000_utils.tm_inverse(e_m, n_m, cfg["central_meridian"], k0=cfg["k0"])
        if cfg["datum_shift"]:
            la, lo, _h = vn2000_utils.vn2000_to_wgs84_datum(la, lo, 0.0)
        latlon_corners.append((la, lo))
    merc_corners = [vn2000_utils.latlon_to_webmercator(la, lo) for (la, lo) in latlon_corners]
    mx = [p[0] for p in merc_corners]
    my = [p[1] for p in merc_corners]
    merc_bbox = (min(mx), min(my), max(mx), max(my))
    center_lat = sum(p[0] for p in latlon_corners) / float(len(latlon_corners))
    center_lon = sum(p[1] for p in latlon_corners) / float(len(latlon_corners))

    # --- 5. Tai anh ve tinh ---
    try:
        image_path, actual_merc = download_satellite_image(merc_bbox, center_lat, cfg)
    except Exception as e:
        forms.alert(u"Loi khi tai anh ve tinh:\n{}".format(e), exitscript=True)
        return

    # --- 5b. Anh xa KHUNG THUC TE cua anh tro lai toa do noi bo Revit ---
    # (merc -> lat/lon -> VN2000 -> noi bo). Nho vay anh duoc dat dung tuyet doi
    # ke ca khi khung tra ve khac chut so voi khung yeu cau, va dung ca khi
    # du an co goc xoay True North.
    amx_min, amy_min, amx_max, amy_max = actual_merc
    merc_rect = [
        (amx_min, amy_min), (amx_max, amy_min),
        (amx_max, amy_max), (amx_min, amy_max),
    ]
    internal_rect = []
    for (mx_, my_) in merc_rect:
        la, lo = vn2000_utils.webmercator_to_latlon(mx_, my_)
        if cfg["datum_shift"]:
            la, lo, _h = vn2000_utils.wgs84_to_vn2000_datum(la, lo, 0.0)
        e_m, n_m = vn2000_utils.tm_forward(la, lo, cfg["central_meridian"], k0=cfg["k0"])
        e_m += cfg["nudge_e"]
        n_m += cfg["nudge_n"]
        ix, iy = vn2000_to_internal(tr, e_m, n_m)
        internal_rect.append((ix, iy))

    img_center = DB.XYZ(
        sum(p[0] for p in internal_rect) / 4.0,
        sum(p[1] for p in internal_rect) / 4.0,
        base_z,
    )
    edge_bottom = (internal_rect[1][0] - internal_rect[0][0],
                   internal_rect[1][1] - internal_rect[0][1])
    edge_left = (internal_rect[3][0] - internal_rect[0][0],
                 internal_rect[3][1] - internal_rect[0][1])
    img_width_ft = math.hypot(edge_bottom[0], edge_bottom[1])
    img_height_ft = math.hypot(edge_left[0], edge_left[1])
    img_rotation = math.atan2(edge_bottom[1], edge_bottom[0])

    footprint = {
        "origin": internal_rect[0],
        "u": (edge_bottom[0] / img_width_ft, edge_bottom[1] / img_width_ft),
        "v": (edge_left[0] / img_height_ft, edge_left[1] / img_height_ft),
        "w_ft": img_width_ft,
        "h_ft": img_height_ft,
    }

    # --- 6. Chuan bi diem dia hinh: phang hoac theo DEM that ---
    dem_points = None
    if cfg["topo_mode"] == "flat":
        dem_points = build_flat_points(x_min, x_max, y_min, y_max, cfg["flat_elev"])
    elif cfg["topo_mode"] == "dem":
        try:
            dem_points = build_dem_points(x_min, x_max, y_min, y_max, base_z, tr, cfg)
        except Exception as e:
            forms.alert(
                u"Khong lay duoc du lieu do cao (DEM):\n{}\n\n"
                u"Cong cu se tiep tuc va chi tao anh ve tinh.".format(e)
            )
            dem_points = None

    # --- 6b. Lay du lieu nha hien trang (lam TRUOC khi mo giao dich Revit) ---
    buildings_data = []
    bld_projected = False
    bld_truncated = 0
    if cfg["bld_mode"] != "none":
        bld_error = None
        try:
            if cfg["bld_mode"] == "osm":
                lat_vals = [p[0] for p in latlon_corners]
                lon_vals = [p[1] for p in latlon_corners]
                buildings_data = download_osm_buildings(
                    min(lat_vals), min(lon_vals), max(lat_vals), max(lon_vals), cfg)
            else:
                buildings_data, bld_projected = load_geojson_buildings(cfg["bld_geojson"], cfg)
        except Exception as e:
            bld_error = u"{}".format(e)
            buildings_data = []

        if bld_error:
            forms.alert(
                u"Khong lay duoc du lieu nha hien trang:\n{}\n\n"
                u"Cong cu se tiep tuc voi anh ve tinh va dia hinh.".format(bld_error))
        elif not buildings_data:
            forms.alert(
                u"Khong tim thay cong trinh nao trong vung da chon.\n"
                u"Voi OpenStreetMap: khu vuc nay co the chua duoc ve nha tren ban do.")
        elif len(buildings_data) > cfg["bld_max_count"]:
            # Giu lai cac nha GAN TAM vung da chon nhat thay vi cat tuy tien
            # theo thu tu may chu tra ve.
            try:
                if bld_projected:
                    c_a = (bbox_info["n_min"] + bbox_info["n_max"]) / 2.0
                    c_b = (bbox_info["e_min"] + bbox_info["e_max"]) / 2.0
                else:
                    c_a = sum(p[0] for p in latlon_corners) / float(len(latlon_corners))
                    c_b = sum(p[1] for p in latlon_corners) / float(len(latlon_corners))

                def _dist2(bld):
                    ring = bld["ring"]
                    a = sum(p[0] for p in ring) / float(len(ring))
                    b = sum(p[1] for p in ring) / float(len(ring))
                    return (a - c_a) ** 2 + (b - c_b) ** 2

                buildings_data.sort(key=_dist2)
            except Exception:
                pass
            bld_truncated = len(buildings_data) - cfg["bld_max_count"]
            buildings_data = buildings_data[:cfg["bld_max_count"]]

    # Du lieu GeoJSON o he toa do chieu: kiem tra xem co that su nam trong/gan
    # vung da chon khong. Neu khong, gan nhu chac chan file dung he toa do khac
    # (Web Mercator, UTM, hay VN2000 mui khac) chu khong phai VN2000 dang chon.
    if buildings_data and bld_projected:
        try:
            a_vals = []
            b_vals = []
            for bld in buildings_data:
                for (a, b) in bld["ring"]:
                    a_vals.append(a)   # Northing
                    b_vals.append(b)   # Easting
            margin = max(bbox_info["width_m"], bbox_info["height_m"], 1000.0) * 5.0
            outside = (min(a_vals) > bbox_info["n_max"] + margin
                       or max(a_vals) < bbox_info["n_min"] - margin
                       or min(b_vals) > bbox_info["e_max"] + margin
                       or max(b_vals) < bbox_info["e_min"] - margin)
            if outside:
                proceed = forms.alert(
                    u"CANH BAO: file GeoJSON dang o he toa do chieu, nhung toa do "
                    u"trong file nam RAT XA vung ban vua chon:\n"
                    u"  File   : E {:.0f}..{:.0f} , N {:.0f}..{:.0f}\n"
                    u"  Vung chon: E {:.0f}..{:.0f} , N {:.0f}..{:.0f}\n\n"
                    u"Rat co the file dung he toa do khac (Web Mercator, UTM, hoac "
                    u"VN2000 mui chieu khac) chu khong phai VN2000 kinh tuyen truc {}.\n"
                    u"Hay chuyen file ve dung he trong QGIS truoc khi dung.\n\n"
                    u"Van tiep tuc tao nha?".format(
                        min(b_vals), max(b_vals), min(a_vals), max(a_vals),
                        bbox_info["e_min"], bbox_info["e_max"],
                        bbox_info["n_min"], bbox_info["n_max"],
                        cfg["central_meridian"]),
                    yes=True, no=True)
                if proceed is not True:
                    buildings_data = []
        except Exception:
            pass

    # --- 7. Tao doi tuong trong Revit ---
    _tran_name = "VN2000 Map: Tao anh ve tinh"
    if dem_points:
        _tran_name += " + Toposolid"
    if buildings_data:
        _tran_name += " + Nha hien trang"
    t = DB.Transaction(doc, _tran_name)
    t.Start()

    # Nuot cac canh bao (warning) cua Revit de khong hien hop thoai chan tien trinh,
    # nhung van ghi lai noi dung de bao cao lai cho nguoi dung o cuoi.
    warning_catcher = WarningCatcher()
    try:
        fh_opts = t.GetFailureHandlingOptions()
        fh_opts.SetFailuresPreprocessor(warning_catcher)
        fh_opts.SetClearAfterRollback(True)
        t.SetFailureHandlingOptions(fh_opts)
    except Exception:
        pass

    toposolid = None
    topo_info = None
    bld_ids = []
    bld_skipped = 0
    bld_tagged = 0
    image_instance = None
    image_info = {}
    draped = False
    texture_log = []
    try:
        image_instance, image_info = place_image(
            doc, active_view, image_path, img_center,
            img_width_ft, img_height_ft, img_rotation
        )

        if dem_points:
            try:
                toposolid, topo_info = create_toposolid(doc, dem_points, cfg)
            except Exception as e:
                # Khong huy toan bo giao dich chi vi Toposolid loi - van giu lai anh ve tinh.
                forms.alert(u"Da tao anh ve tinh thanh cong, nhung tao Toposolid bi loi:\n{}".format(e))

        # Phu anh ve tinh len mat tren cua Toposolid (de anh hien ca trong 3D/render)
        if toposolid is not None and cfg["drape_image"]:
            try:
                mat = create_image_material(
                    doc, image_path,
                    "VN2000 Map - Satellite",
                    img_width_ft, img_height_ft,
                    origin_ft=footprint["origin"],
                    log=texture_log,
                )
                if mat is not None:
                    doc.Regenerate()
                    painted_n, total_up = paint_top_face(doc, toposolid, mat.Id)
                    draped = painted_n > 0
                    texture_log.append(
                        u"da paint {}/{} mat huong len cua Toposolid".format(painted_n, total_up))
            except Exception as e:
                forms.alert(u"Khong phu duoc anh len Toposolid:\n{}".format(e))

        # Tao cac khoi nha hien trang (bao canh)
        if buildings_data:
            try:
                base_z_resolver = make_base_z_resolver(cfg, dem_points, plane_z=base_z)
                bld_ids, bld_skipped, bld_tagged = create_context_buildings(
                    doc, buildings_data, tr, cfg, base_z_resolver, projected=bld_projected)
            except Exception as e:
                # Khong huy ca giao dich chi vi phan nha bi loi
                forms.alert(u"Loi khi tao nha hien trang:\n{}".format(e))

        t.Commit()
    except Exception as e:
        t.RollBack()
        forms.alert(u"Loi khi tao doi tuong trong Revit:\n{}".format(e))
        return

    # --- 7b. Gop cac nha hien trang vao 1 Group ---
    # Lam trong GIAO DICH RIENG: neu Revit khong cho group loai doi tuong nay
    # thi cac khoi nha van duoc giu nguyen thay vi mat ca me.
    group_name = None
    group_error = None
    if bld_ids and cfg["bld_group"]:
        t2 = DB.Transaction(doc, "VN2000 Map: Group nha hien trang")
        try:
            t2.Start()
            group_warnings = WarningCatcher()
            try:
                fh2 = t2.GetFailureHandlingOptions()
                fh2.SetFailuresPreprocessor(group_warnings)
                t2.SetFailureHandlingOptions(fh2)
            except Exception:
                pass
            _grp, group_name = group_context_buildings(doc, bld_ids, BUILDING_TAG)
            t2.Commit()
        except Exception as e:
            try:
                t2.RollBack()
            except Exception:
                pass
            group_error = u"{}".format(e)

    # Chon & zoom toi anh vua tao de nguoi dung thay ngay (anh la doi tuong
    # rieng cua tung view - chi hien trong view da chay cong cu).
    try:
        if image_instance:
            ids = List[DB.ElementId]()
            ids.Add(image_instance.Id)
            uidoc.Selection.SetElementIds(ids)
            uidoc.ShowElements(image_instance.Id)
            uidoc.RefreshActiveView()
    except Exception:
        pass

    msg = (
        u"Da tao xong!\n\n"
        u"- Anh ve tinh: yeu cau {:.1f} x {:.1f} m, thuc te dat duoc {:.1f} m ben rong "
        u"(kinh tuyen truc {}, k0 = {}).\n"
        u"- Anh da duoc CHON san va zoom toi trong view '{}'.\n"
    ).format(
        bbox_info["width_m"], bbox_info["height_m"],
        image_info.get("actual_width_m", 0.0),
        cfg["central_meridian"], cfg["k0"],
        active_view.Name,
    )
    msg += u"- Tam vung: lat {:.6f}, lon {:.6f} (kiem tra lai tren Google Maps neu nghi ngo).\n".format(
        center_lat, center_lon)
    msg += u"- Chuyen doi datum VN-2000 -> WGS-84: {}\n".format(
        u"CO ap dung" if cfg["datum_shift"] else u"KHONG ap dung")
    if abs(cfg["nudge_e"]) > 1e-9 or abs(cfg["nudge_n"]) > 1e-9:
        msg += u"- Hieu chinh them: Dong {:+.2f} m, Bac {:+.2f} m\n".format(
            cfg["nudge_e"], cfg["nudge_n"])

    # Bao cao do chinh xac vi tri dat anh (khong de that bai am tham)
    cerr = image_info.get("center_error_m")
    if cerr is None:
        msg += u"- ⚠ Khong doc duoc vi tri thuc te cua anh de kiem tra ({}).\n".format(
            image_info.get("center_method", u""))
    elif cerr > 0.5:
        msg += (u"- ⚠ Anh con lech tam {:.2f} m so voi vung da chon ({}).\n"
                u"  Hay chon anh va di chuyen tay, hoac bao lai de kiem tra tiep.\n").format(
            cerr, image_info.get("center_method", u""))
    else:
        msg += u"- Vi tri dat anh: khop tam, sai lech {:.3f} m.\n".format(cerr)
    if image_info.get("center_error_note"):
        msg += u"  ({})\n".format(image_info["center_error_note"])
    if abs(image_info.get("rotated_deg", 0.0)) > 0.0001:
        msg += (u"- Da xoay anh {:.4f}° cho khop Bac luoi VN2000 "
                u"(do hoi tu kinh tuyen).\n").format(image_info["rotated_deg"])
    if image_info.get("rotate_note"):
        msg += u"- ⚠ {}\n".format(image_info["rotate_note"])
    if image_info.get("size_error_w_m") is not None:
        msg += u"- Sai lech kich thuoc anh: rong {:.3f} m, cao {:.3f} m.\n".format(
            image_info.get("size_error_w_m") or 0.0,
            image_info.get("size_error_h_m") or 0.0)
    if toposolid is not None:
        msg += u"- Che do dia hinh: {}\n".format(
            u"PHANG" if cfg["topo_mode"] == "flat" else u"theo DEM that")
        msg += u"- Phu anh len mat Toposolid: {}\n".format(
            u"THANH CONG" if draped else (u"khong thuc hien" if not cfg["drape_image"] else u"THAT BAI"))
        if texture_log:
            msg += u"  Chi tiet gan texture:\n    - " + u"\n    - ".join(texture_log) + u"\n"
            msg += (u"  (Neu ty le van chua dung: mo Material Browser -> vat lieu "
                    u"'VN2000 Map - Satellite' -> Appearance -> Scale, dat Width = {:.0f} mm, "
                    u"Height = {:.0f} mm)\n").format(
                ft_to_m(img_width_ft) * 1000.0, ft_to_m(img_height_ft) * 1000.0)
    if not image_info.get("resized", False):
        msg += (
            u"\n  ⚠ Khong dat duoc kich thuoc that cho anh (anh dang o kich thuoc goc theo DPI, "
            u"rat nho so voi mat bang nen de bi 'mat tich').\n"
            u"  Cach xu ly nhanh: chon anh (da duoc chon san), vao Properties -> Width, "
            u"nhap {:.0f} mm, Lock Proportions dang bat se tu chinh Height.\n"
        ).format(bbox_info["width_m"] * 1000.0)
    if toposolid and topo_info:
        msg += (
            u"- Da tao Toposolid tu DEM ({}):\n"
            u"    Cao do dia hinh: {:.2f} m  ->  {:.2f} m\n"
            u"    Level goc dung de tao: cao do {:.2f} m{}\n"
            u"    Do day Type dang dung: {:.2f} m\n"
        ).format(
            cfg["dem_dataset"],
            topo_info["min_elev_m"], topo_info["max_elev_m"],
            topo_info["level_elev_m"],
            u" (Level moi do cong cu tu tao)" if topo_info["level_created"] else u"",
            topo_info["thickness_m"],
        )
        if not topo_info["shaped_ok"]:
            msg += (
                u"\n  ⚠ Canh bao: Revit co ve da BO QUA buoc uon be mat theo dia hinh "
                u"(khoi ra gan nhu phang). Nguyen nhan thuong gap: Type Toposolid qua day "
                u"so voi chenh cao dia hinh, hoac Level goc chua du thap.\n"
                u"  Cach xu ly: tao 1 ToposolidType mong hon (vi du 300mm) roi chay lai, "
                u"hoac bat tuy chon 'Tu tao Level phu' trong hop thoai.\n"
            )
        msg += u"\n  (Luu y: DEM mien phi ~30m/pixel, chi phu hop lam boi canh - khong thay du lieu khao sat thuc te.)"

    if cfg["bld_mode"] != "none":
        msg += u"\n- Nha 3D hien trang: da tao {} khoi ({}).\n".format(
            len(bld_ids),
            u"nguon OpenStreetMap" if cfg["bld_mode"] == "osm" else u"nguon file GeoJSON")
        if bld_skipped:
            msg += u"    Bo qua {} footprint loi (tu cat, qua nho hoac toa do hong).\n".format(
                bld_skipped)
        if bld_truncated:
            msg += u"    ⚠ Con {} nha nua CHUA tao do vuot gioi han {} da dat.\n".format(
                bld_truncated, cfg["bld_max_count"])
        if bld_ids:
            msg += u"    Cao do chan nha lay theo: {}\n".format(
                u"dia hinh da tao (diem DEM gan nhat)"
                if (cfg["bld_follow_terrain"] and dem_points)
                else u"cao do co dinh {:.2f} m".format(cfg["bld_base_elev"]))
            if cfg["bld_group"]:
                if group_name:
                    msg += u"    Da gop toan bo vao Group: '{}'\n".format(group_name)
                elif group_error:
                    msg += u"    ⚠ Khong group duoc: {}\n".format(group_error)
                    msg += u"      Cac khoi nha van con nguyen trong model.\n"
                    if bld_tagged:
                        msg += (u"      Co the chon lai ca nhom bang bo loc "
                                u"Comments = '{}'.\n").format(BUILDING_TAG)
                else:
                    msg += u"    Da gop toan bo vao 1 Group (chua dat duoc ten rieng).\n"
            if bld_tagged >= len(bld_ids):
                msg += u"    (Category Generic Model, tham so Comments = '{}')\n".format(
                    BUILDING_TAG)
            elif bld_tagged:
                msg += u"    (Category Generic Model; chi {}/{} khoi gan duoc Comments = '{}')\n".format(
                    bld_tagged, len(bld_ids), BUILDING_TAG)
            else:
                msg += u"    (Category Generic Model; khong gan duoc tham so Comments)\n"

    if warning_catcher.messages:
        uniq = []
        for m in warning_catcher.messages:
            if m not in uniq:
                uniq.append(m)
        msg += u"\n\nCanh bao Revit da ghi nhan trong qua trinh tao:\n- " + u"\n- ".join(uniq[:5])

    forms.alert(msg, title=u"VN2000 Map")


if __name__ == "__main__":
    main()
