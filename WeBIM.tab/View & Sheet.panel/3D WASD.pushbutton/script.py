# -*- coding: utf-8 -*-
# Cửa sổ chạy modeless + dùng ExternalEvent / DispatcherTimer nên engine phải
# sống tiếp sau khi main() kết thúc.
__persistentengine__ = True

"""3D WASD Navigator: Control the active 3D view with WASD + QE + Arrow keys."""

__title__ = "3D\nWASD"
__author__ = "WeBIM"
__doc__ = (
    u"Điều khiển View 3D đang mở bằng bàn phím ngay cả khi đang focus vào View 3D: "
    u"WASD di chuyển, Q/E xuống/lên, phím mũi tên xoay góc nhìn, F8 tạm dừng."
)

import ctypes
from ctypes import wintypes
import math
import time
import clr

clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
clr.AddReference("WindowsBase")

from System import TimeSpan
from System.Windows import Application, Visibility
from System.Windows.Input import Key, Keyboard
from System.Windows.Media import SolidColorBrush, Color
from System.Windows.Threading import DispatcherTimer

from pyrevit import revit, DB, UI, forms

FEET_TO_METERS = 0.3048
METERS_TO_FEET = 1.0 / FEET_TO_METERS
TICK_MS = 50                 # 20 Hz polling
MIN_FRAME_COOLDOWN = 0.08    # Breathing room (s) after Revit commits a frame

# Brushes for HUD feedback
BRUSH_KEY_IDLE = SolidColorBrush(Color.FromRgb(45, 55, 72))       # #2D3748
BRUSH_KEY_ACTIVE = SolidColorBrush(Color.FromRgb(49, 130, 206))   # #3182CE
BRUSH_KEY_BORDER_IDLE = SolidColorBrush(Color.FromRgb(74, 85, 104))
BRUSH_KEY_BORDER_ACT = SolidColorBrush(Color.FromRgb(144, 205, 244))

BRUSH_FOCUS_ON = SolidColorBrush(Color.FromRgb(72, 187, 120))     # #48BB78
BRUSH_FOCUS_OFF = SolidColorBrush(Color.FromRgb(237, 137, 54))    # #ED8936
BRUSH_TEXT_ON = SolidColorBrush(Color.FromRgb(198, 246, 213))
BRUSH_TEXT_OFF = SolidColorBrush(Color.FromRgb(254, 235, 200))
BRUSH_BTN_ON = SolidColorBrush(Color.FromRgb(47, 133, 90))        # #2F855A
BRUSH_BTN_OFF = SolidColorBrush(Color.FromRgb(183, 121, 31))      # #B7791F

BRUSH_BADGE_PERSP = SolidColorBrush(Color.FromRgb(43, 108, 176))
BRUSH_BADGE_ORTHO = SolidColorBrush(Color.FromRgb(183, 121, 31))

NAV_KEYS = (
    Key.W, Key.A, Key.S, Key.D, Key.Q, Key.E,
    Key.Up, Key.Down, Key.Left, Key.Right
)

# Win32 Low-Level Keyboard Hook constants & mappings
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_F8 = 0x77
VK_R = 0x52

VK_TO_TAG = {
    0x57: "W",
    0x41: "A",
    0x53: "S",
    0x44: "D",
    0x51: "Q",
    0x45: "E",
    0x26: "UP",
    0x28: "DOWN",
    0x25: "LEFT",
    0x27: "RIGHT",
}


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


HOOKPROC_TYPE = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)

_USER32 = ctypes.windll.user32
_KERNEL32 = ctypes.windll.kernel32

_USER32.SetWindowsHookExW.argtypes = [c_int if False else ctypes.c_int, HOOKPROC_TYPE, ctypes.c_void_p, wintypes.DWORD]
_USER32.SetWindowsHookExW.restype = ctypes.c_void_p
_USER32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
_USER32.CallNextHookEx.restype = ctypes.c_ssize_t
_USER32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
_USER32.UnhookWindowsHookEx.restype = wintypes.BOOL
_USER32.GetForegroundWindow.argtypes = []
_USER32.GetForegroundWindow.restype = ctypes.c_void_p
_USER32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
_USER32.GetWindowThreadProcessId.restype = wintypes.DWORD
_USER32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_USER32.GetAsyncKeyState.restype = ctypes.c_short
_KERNEL32.GetCurrentProcessId.argtypes = []
_KERNEL32.GetCurrentProcessId.restype = wintypes.DWORD
_KERNEL32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_KERNEL32.GetModuleHandleW.restype = ctypes.c_void_p

_CURRENT_PID = _KERNEL32.GetCurrentProcessId()


def _is_revit_foreground():
    try:
        hwnd = _USER32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD(0)
        _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value == _CURRENT_PID
    except Exception:
        return False


def _is_vk_down(vk):
    try:
        return bool(_USER32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


class NavState(object):
    """Holds coalesced input state between the WPF timer and Revit ExternalEvent."""
    def __init__(self):
        self.busy = False
        self.pending_command = None  # "move" | "reset_horizon" | "to_perspective"
        self.f_input = 0.0
        self.r_input = 0.0
        self.u_input = 0.0
        self.yaw_input = 0.0
        self.pitch_input = 0.0
        self.speed_mult = 1.0
        self.move_speed_mps = 5.0
        self.rot_speed_dps = 55.0
        self.walk_mode = True
        self.last_move_time = 0.0
        self.last_exec_end = 0.0


NAV_STATE = NavState()
HUD_WINDOW = None
HOOK_HANDLE = None
HOOK_CALLBACK_REF = None
HOOK_PRESSED_TAGS = set()
HOOK_TOGGLE_REQUESTED = False
HOOK_RESET_REQUESTED = False
CAPTURE_ENABLED = True


def _safe_normalize(vec, fallback=None):
    length = vec.GetLength()
    if length < 1e-6:
        return fallback
    return vec / length


def _get_basis_vectors(view, walk_mode):
    orient = view.GetOrientation()
    eye = orient.EyePosition
    fwd = _safe_normalize(orient.ForwardDirection, DB.XYZ.BasisY)
    up = _safe_normalize(orient.UpDirection, DB.XYZ.BasisZ)
    world_z = DB.XYZ.BasisZ

    right = _safe_normalize(fwd.CrossProduct(up))
    if right is None:
        right = _safe_normalize(fwd.CrossProduct(DB.XYZ.BasisY), DB.XYZ.BasisX)

    horiz_fwd = _safe_normalize(DB.XYZ(fwd.X, fwd.Y, 0.0))
    if horiz_fwd is None:
        sign = 1.0 if fwd.Z < 0 else -1.0
        horiz_fwd = _safe_normalize(DB.XYZ(up.X * sign, up.Y * sign, 0.0), DB.XYZ.BasisY)

    horiz_right = _safe_normalize(horiz_fwd.CrossProduct(world_z), DB.XYZ.BasisX)

    if walk_mode:
        return eye, fwd, up, right, horiz_fwd, horiz_right
    return eye, fwd, up, right, fwd, right


def _compute_new_orientation(view, state, dt_sec, move_eye=True):
    """Computes the next ViewOrientation3D from current orientation and NavState."""
    eye, fwd, up, right, move_fwd, move_right = _get_basis_vectors(view, state.walk_mode)
    world_z = DB.XYZ.BasisZ

    new_eye = eye
    if move_eye:
        step_ft = state.move_speed_mps * state.speed_mult * dt_sec * METERS_TO_FEET
        delta = DB.XYZ.Zero
        if abs(state.f_input) > 1e-6:
            delta = delta + move_fwd * (state.f_input * step_ft)
        if abs(state.r_input) > 1e-6:
            delta = delta + move_right * (state.r_input * step_ft)
        if abs(state.u_input) > 1e-6:
            delta = delta + world_z * (state.u_input * step_ft)
        new_eye = eye + delta

    new_fwd = fwd
    new_up = up

    # Yaw around world Z (left = +, right = -)
    if abs(state.yaw_input) > 1e-6:
        dyaw = math.radians(state.rot_speed_dps * state.speed_mult * dt_sec * state.yaw_input)
        rot_z = DB.Transform.CreateRotation(world_z, dyaw)
        new_fwd = _safe_normalize(rot_z.OfVector(new_fwd), new_fwd)
        new_up = _safe_normalize(rot_z.OfVector(new_up), new_up)
        right = _safe_normalize(new_fwd.CrossProduct(new_up), right)

    # Pitch around camera right vector (up = +, down = -)
    if abs(state.pitch_input) > 1e-6:
        dpitch = math.radians(state.rot_speed_dps * state.speed_mult * dt_sec * state.pitch_input)
        rot_r = DB.Transform.CreateRotation(right, dpitch)
        cand_fwd = _safe_normalize(rot_r.OfVector(new_fwd), new_fwd)
        if abs(cand_fwd.Z) < 0.985:
            new_fwd = cand_fwd
            new_up = _safe_normalize(right.CrossProduct(new_fwd), new_up)

    ortho_right = _safe_normalize(new_fwd.CrossProduct(new_up), right)
    new_up = _safe_normalize(ortho_right.CrossProduct(new_fwd), world_z)
    new_fwd = _safe_normalize(new_fwd, DB.XYZ.BasisY)

    return DB.ViewOrientation3D(new_eye, new_up, new_fwd)


def _get_active_uiview(active_uidoc, view_id):
    try:
        for uiview in active_uidoc.GetOpenUIViews():
            if uiview.ViewId == view_id:
                return uiview
    except Exception:
        pass
    return None


def _pan_and_zoom_orthographic(uiview, view, state, dt_sec):
    """Pans (A/D/Q/E) and zooms (W/S) an Orthographic 3D view without a Transaction."""
    if uiview is None:
        return
    # Zoom with W / S
    if abs(state.f_input) > 1e-6:
        zoom_factor = 1.0 + (0.08 * state.f_input * state.speed_mult)
        zoom_factor = max(0.75, min(1.35, zoom_factor))
        uiview.Zoom(zoom_factor)

    # Pan with A / D (horizontal) and Q / E (vertical)
    if abs(state.r_input) > 1e-6 or abs(state.u_input) > 1e-6:
        corners = uiview.GetZoomCorners()
        if corners and len(corners) >= 2:
            p1 = corners[0]
            p2 = corners[1]
            span = p1.DistanceTo(p2)
            # Scale pan step proportionally to current zoom span or speed slider
            step_ft = max(span * 0.035, state.move_speed_mps * METERS_TO_FEET * dt_sec) * state.speed_mult
            _, _, up, right, _, _ = _get_basis_vectors(view, walk_mode=False)
            delta = DB.XYZ.Zero
            if abs(state.r_input) > 1e-6:
                delta = delta + right * (state.r_input * step_ft)
            if abs(state.u_input) > 1e-6:
                delta = delta + up * (state.u_input * step_ft)
            uiview.ZoomAndCenterRectangle(p1 + delta, p2 + delta)


class NavExternalHandler(UI.IExternalEventHandler):
    """Executes 3D camera updates inside a valid Revit API context."""

    def Execute(self, uiapp):
        try:
            cmd = NAV_STATE.pending_command
            NAV_STATE.pending_command = None
            if not cmd:
                return

            active_uidoc = uiapp.ActiveUIDocument
            if active_uidoc is None:
                self._notify_hud(None, u"Không có tài liệu Revit nào đang mở.")
                return

            doc = active_uidoc.Document
            view = active_uidoc.ActiveView

            if not isinstance(view, DB.View3D) or view.IsTemplate:
                self._notify_hud(None, u"View hiện tại không phải View 3D. Hãy mở 1 View 3D.")
                return

            if view.IsLocked:
                self._notify_hud(view, u"View 3D đang bị khóa (Locked). Hãy mở khóa để di chuyển.")
                return

            if cmd == "to_perspective":
                t = DB.Transaction(doc, "WeBIM 3D: Switch to Perspective")
                try:
                    t.Start()
                    view.ToggleToPerspective()
                    t.Commit()
                    self._notify_hud(view, None)
                except Exception as ex:
                    if t.HasStarted():
                        t.RollBack()
                    self._notify_hud(view, u"Không thể chuyển Perspective: {}".format(str(ex)))
                return

            if cmd == "reset_horizon":
                orient = view.GetOrientation()
                fwd = orient.ForwardDirection
                horiz_fwd = _safe_normalize(DB.XYZ(fwd.X, fwd.Y, 0.0), DB.XYZ.BasisY)
                new_orient = DB.ViewOrientation3D(orient.EyePosition, DB.XYZ.BasisZ, horiz_fwd)
                t = DB.Transaction(doc, "WeBIM 3D: Reset Horizon")
                try:
                    t.Start()
                    view.SetOrientation(new_orient)
                    t.Commit()
                    self._notify_hud(view, None)
                except Exception as ex:
                    if t.HasStarted():
                        t.RollBack()
                    self._notify_hud(view, u"Lỗi cân bằng góc nhìn: {}".format(str(ex)))
                return

            if cmd == "move":
                now = time.time()
                if NAV_STATE.last_move_time > 0.0:
                    dt_sec = max(0.03, min(0.25, now - NAV_STATE.last_move_time))
                else:
                    dt_sec = TICK_MS / 1000.0
                NAV_STATE.last_move_time = now

                if not view.IsPerspective:
                    # Orthographic: pan/zoom via UIView (no Transaction, instant!)
                    uiview = _get_active_uiview(active_uidoc, view.Id)
                    _pan_and_zoom_orthographic(uiview, view, NAV_STATE, dt_sec)

                    # Only rotate if Arrow keys are pressed
                    if abs(NAV_STATE.yaw_input) > 1e-6 or abs(NAV_STATE.pitch_input) > 1e-6:
                        new_orient = _compute_new_orientation(view, NAV_STATE, dt_sec, move_eye=False)
                        t = DB.Transaction(doc, "WeBIM 3D: Orbit")
                        try:
                            t.Start()
                            view.SetOrientation(new_orient)
                            t.Commit()
                        except Exception as ex:
                            if t.HasStarted():
                                t.RollBack()
                            self._notify_hud(view, u"Lỗi xoay 3D: {}".format(str(ex)))
                            return
                else:
                    # Perspective: move EyePosition + rotate via ViewOrientation3D
                    new_orient = _compute_new_orientation(view, NAV_STATE, dt_sec, move_eye=True)
                    t = DB.Transaction(doc, "WeBIM 3D: WASD Navigate")
                    try:
                        t.Start()
                        view.SetOrientation(new_orient)
                        t.Commit()
                    except Exception as ex:
                        if t.HasStarted():
                            t.RollBack()
                        self._notify_hud(view, u"Lỗi di chuyển 3D: {}".format(str(ex)))
                        return

                self._notify_hud(view, None)

        finally:
            NAV_STATE.last_exec_end = time.time()
            NAV_STATE.busy = False

    def _notify_hud(self, view, error_msg):
        if HUD_WINDOW is None:
            return
        try:
            if view is not None:
                orient = view.GetOrientation()
                eye = orient.EyePosition
                info = {
                    "name": view.Name,
                    "is_perspective": view.IsPerspective,
                    "is_locked": view.IsLocked,
                    "x_m": eye.X * FEET_TO_METERS,
                    "y_m": eye.Y * FEET_TO_METERS,
                    "z_m": eye.Z * FEET_TO_METERS,
                    "error": error_msg,
                }
            else:
                info = {"error": error_msg}
            HUD_WINDOW.update_view_info(info)
        except Exception:
            pass

    def GetName(self):
        return "WeBIM - 3D WASD Navigator"


NAV_HANDLER = NavExternalHandler()
NAV_EVENT = UI.ExternalEvent.Create(NAV_HANDLER)


def _uninstall_keyboard_hook():
    global HOOK_HANDLE, HOOK_CALLBACK_REF
    HOOK_PRESSED_TAGS.clear()
    if HOOK_HANDLE:
        try:
            _USER32.UnhookWindowsHookEx(HOOK_HANDLE)
        except Exception:
            pass
        HOOK_HANDLE = None
    HOOK_CALLBACK_REF = None


def _install_keyboard_hook():
    global HOOK_HANDLE, HOOK_CALLBACK_REF
    _uninstall_keyboard_hook()

    def _hook_proc(nCode, wParam, lParam):
        try:
            if nCode >= 0 and HUD_WINDOW is not None and _is_revit_foreground():
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = kb.vkCode
                is_down = (wParam == WM_KEYDOWN or wParam == WM_SYSKEYDOWN)
                is_up = (wParam == WM_KEYUP or wParam == WM_SYSKEYUP)

                if vk == VK_F8 and is_down:
                    global HOOK_TOGGLE_REQUESTED
                    HOOK_TOGGLE_REQUESTED = True
                    return 1

                if CAPTURE_ENABLED:
                    if vk == VK_R and is_down:
                        global HOOK_RESET_REQUESTED
                        HOOK_RESET_REQUESTED = True
                        return 1

                    tag = VK_TO_TAG.get(vk)
                    if tag is not None:
                        if is_down:
                            HOOK_PRESSED_TAGS.add(tag)
                            return 1
                        elif is_up:
                            HOOK_PRESSED_TAGS.discard(tag)
                            return 1
        except Exception:
            pass
        return _USER32.CallNextHookEx(HOOK_HANDLE, nCode, wParam, lParam)

    HOOK_CALLBACK_REF = HOOKPROC_TYPE(_hook_proc)
    HOOK_HANDLE = _USER32.SetWindowsHookExW(WH_KEYBOARD_LL, HOOK_CALLBACK_REF, None, 0)
    if not HOOK_HANDLE:
        hmod = _KERNEL32.GetModuleHandleW(None)
        HOOK_HANDLE = _USER32.SetWindowsHookExW(WH_KEYBOARD_LL, HOOK_CALLBACK_REF, hmod, 0)
    return bool(HOOK_HANDLE)


class WasdHudWindow(forms.WPFWindow):
    """Floating modeless HUD for WASD + QE 3D view navigation."""

    def __init__(self, xaml_file, initial_view):
        forms.WPFWindow.__init__(self, xaml_file)
        self.pad_active_tag = None
        self.swap_qe = False
        self._last_active_tags = set()
        self.hook_active = False

        self.key_borders = {
            "W": self.key_W,
            "A": self.key_A,
            "S": self.key_S,
            "D": self.key_D,
            "Q": self.key_Q,
            "E": self.key_E,
            "UP": self.key_Up,
            "DOWN": self.key_Down,
            "LEFT": self.key_Left,
            "RIGHT": self.key_Right,
            "R": self.key_R,
        }

        self.PreviewKeyDown += self.on_preview_key_down
        self.PreviewKeyUp += self.on_preview_key_up
        self.Closing += self.on_window_closing

        if initial_view is not None:
            orient = initial_view.GetOrientation()
            eye = orient.EyePosition
            self.update_view_info({
                "name": initial_view.Name,
                "is_perspective": initial_view.IsPerspective,
                "is_locked": initial_view.IsLocked,
                "x_m": eye.X * FEET_TO_METERS,
                "y_m": eye.Y * FEET_TO_METERS,
                "z_m": eye.Z * FEET_TO_METERS,
                "error": u"View 3D đang bị khóa (Locked)." if initial_view.IsLocked else None,
            })

        self.hook_active = _install_keyboard_hook()
        self._refresh_capture_ui()

        self.timer = DispatcherTimer()
        self.timer.Interval = TimeSpan.FromMilliseconds(TICK_MS)
        self.timer.Tick += self.on_timer_tick
        self.timer.Start()

    def _refresh_capture_ui(self):
        if CAPTURE_ENABLED:
            self.dot_focus.Fill = BRUSH_FOCUS_ON
            self.lbl_focus_status.Text = (
                u"Đang BẬT — Bấm WASD ngay trong View 3D"
                if self.hook_active
                else u"Đang BẬT — Click HUD để điều khiển phím"
            )
            self.lbl_focus_status.Foreground = BRUSH_TEXT_ON
            self.btn_toggle_capture.Content = u"Tạm dừng (F8)"
            self.btn_toggle_capture.Background = BRUSH_BTN_ON
        else:
            self.dot_focus.Fill = BRUSH_FOCUS_OFF
            self.lbl_focus_status.Text = u"Đã TẠM DỪNG — Phím trả về Revit"
            self.lbl_focus_status.Foreground = BRUSH_TEXT_OFF
            self.btn_toggle_capture.Content = u"Bật phím (F8)"
            self.btn_toggle_capture.Background = BRUSH_BTN_OFF

    def toggle_capture(self):
        global CAPTURE_ENABLED
        CAPTURE_ENABLED = not CAPTURE_ENABLED
        if not CAPTURE_ENABLED:
            HOOK_PRESSED_TAGS.clear()
            NAV_STATE.last_move_time = 0.0
            self._highlight_keys(set())
        self._refresh_capture_ui()

    def on_toggle_capture_click(self, sender, args):
        self.toggle_capture()

    def on_preview_key_down(self, sender, args):
        if args.Key == Key.Escape:
            self.Close()
            args.Handled = True
            return
        if args.Key == Key.F8 and not self.hook_active:
            self.toggle_capture()
            args.Handled = True
            return
        if args.Key == Key.R and CAPTURE_ENABLED:
            if not NAV_STATE.busy:
                NAV_STATE.pending_command = "reset_horizon"
                NAV_STATE.busy = True
                NAV_EVENT.Raise()
            args.Handled = True
            return
        if args.Key in NAV_KEYS and CAPTURE_ENABLED:
            args.Handled = True

    def on_preview_key_up(self, sender, args):
        if args.Key in NAV_KEYS:
            args.Handled = True

    def on_window_closing(self, sender, args):
        global HUD_WINDOW
        try:
            self.timer.Stop()
        except Exception:
            pass
        _uninstall_keyboard_hook()
        if HUD_WINDOW is self:
            HUD_WINDOW = None

    def on_pad_down(self, sender, args):
        tag = getattr(sender, "Tag", None)
        if tag == "R":
            if not NAV_STATE.busy:
                NAV_STATE.pending_command = "reset_horizon"
                NAV_STATE.busy = True
                NAV_EVENT.Raise()
            return
        self.pad_active_tag = tag
        try:
            sender.CaptureMouse()
        except Exception:
            pass

    def on_pad_up(self, sender, args):
        self.pad_active_tag = None
        try:
            sender.ReleaseMouseCapture()
        except Exception:
            pass

    def on_mode_changed(self, sender, args):
        NAV_STATE.walk_mode = bool(self.rad_walk.IsChecked)

    def on_speed_changed(self, sender, args):
        val = round(float(self.sld_move_speed.Value), 1)
        NAV_STATE.move_speed_mps = val
        if hasattr(self, "lbl_move_speed"):
            self.lbl_move_speed.Text = u"{:.1f} m/s".format(val)

    def on_rot_speed_changed(self, sender, args):
        val = int(round(float(self.sld_rot_speed.Value)))
        NAV_STATE.rot_speed_dps = float(val)
        if hasattr(self, "lbl_rot_speed"):
            self.lbl_rot_speed.Text = u"{} °/s".format(val)

    def on_swap_qe_changed(self, sender, args):
        self.swap_qe = bool(self.chk_swap_qe.IsChecked)
        if self.swap_qe:
            self.lbl_Q_sub.Text = u"Lên"
            self.lbl_E_sub.Text = u"Xuống"
        else:
            self.lbl_Q_sub.Text = u"Xuống"
            self.lbl_E_sub.Text = u"Lên"

    def on_toggle_perspective_click(self, sender, args):
        if not NAV_STATE.busy:
            NAV_STATE.pending_command = "to_perspective"
            NAV_STATE.busy = True
            NAV_EVENT.Raise()

    def _highlight_keys(self, active_tags):
        if active_tags == self._last_active_tags:
            return
        self._last_active_tags = set(active_tags)
        for tag, border in self.key_borders.items():
            if tag in active_tags:
                border.Background = BRUSH_KEY_ACTIVE
                border.BorderBrush = BRUSH_KEY_BORDER_ACT
            else:
                border.Background = BRUSH_KEY_IDLE
                border.BorderBrush = BRUSH_KEY_BORDER_IDLE

    def _collect_active_tags(self):
        active_tags = set()
        if self.pad_active_tag:
            active_tags.add(self.pad_active_tag)

        if CAPTURE_ENABLED:
            if self.hook_active:
                active_tags.update(HOOK_PRESSED_TAGS)
            elif self.IsActive:
                if Keyboard.IsKeyDown(Key.W):
                    active_tags.add("W")
                if Keyboard.IsKeyDown(Key.S):
                    active_tags.add("S")
                if Keyboard.IsKeyDown(Key.A):
                    active_tags.add("A")
                if Keyboard.IsKeyDown(Key.D):
                    active_tags.add("D")
                if Keyboard.IsKeyDown(Key.Q):
                    active_tags.add("Q")
                if Keyboard.IsKeyDown(Key.E):
                    active_tags.add("E")
                if Keyboard.IsKeyDown(Key.Up):
                    active_tags.add("UP")
                if Keyboard.IsKeyDown(Key.Down):
                    active_tags.add("DOWN")
                if Keyboard.IsKeyDown(Key.Left):
                    active_tags.add("LEFT")
                if Keyboard.IsKeyDown(Key.Right):
                    active_tags.add("RIGHT")
        return active_tags

    def on_timer_tick(self, sender, args):
        global HOOK_TOGGLE_REQUESTED, HOOK_RESET_REQUESTED
        if HOOK_TOGGLE_REQUESTED:
            HOOK_TOGGLE_REQUESTED = False
            self.toggle_capture()
        if HOOK_RESET_REQUESTED:
            HOOK_RESET_REQUESTED = False
            if not NAV_STATE.busy:
                NAV_STATE.pending_command = "reset_horizon"
                NAV_STATE.busy = True
                NAV_EVENT.Raise()
            return

        if not HOOK_PRESSED_TAGS and not self.pad_active_tag and not self.IsActive:
            if self._last_active_tags:
                self._highlight_keys(set())
            NAV_STATE.last_move_time = 0.0
            return

        active_tags = self._collect_active_tags()
        self._highlight_keys(active_tags)

        if not active_tags:
            NAV_STATE.last_move_time = 0.0
            return

        if NAV_STATE.busy:
            return
        if (time.time() - NAV_STATE.last_exec_end) < MIN_FRAME_COOLDOWN:
            return

        f_in = (1.0 if "W" in active_tags else 0.0) - (1.0 if "S" in active_tags else 0.0)
        r_in = (1.0 if "D" in active_tags else 0.0) - (1.0 if "A" in active_tags else 0.0)
        if self.swap_qe:
            u_in = (1.0 if "Q" in active_tags else 0.0) - (1.0 if "E" in active_tags else 0.0)
        else:
            u_in = (1.0 if "E" in active_tags else 0.0) - (1.0 if "Q" in active_tags else 0.0)

        yaw_in = (1.0 if "LEFT" in active_tags else 0.0) - (1.0 if "RIGHT" in active_tags else 0.0)
        pitch_in = (1.0 if "UP" in active_tags else 0.0) - (1.0 if "DOWN" in active_tags else 0.0)

        mult = 1.0
        if _is_vk_down(VK_SHIFT):
            mult = 3.0
        elif _is_vk_down(VK_CONTROL):
            mult = 0.25

        if f_in == 0.0 and r_in == 0.0 and u_in == 0.0 and yaw_in == 0.0 and pitch_in == 0.0:
            return

        NAV_STATE.f_input = f_in
        NAV_STATE.r_input = r_in
        NAV_STATE.u_input = u_in
        NAV_STATE.yaw_input = yaw_in
        NAV_STATE.pitch_input = pitch_in
        NAV_STATE.speed_mult = mult
        NAV_STATE.pending_command = "move"
        NAV_STATE.busy = True
        NAV_EVENT.Raise()

    def update_view_info(self, info):
        if "name" in info:
            self.lbl_view_name.Text = u"View: {}".format(info["name"])
            is_persp = info.get("is_perspective", True)
            if is_persp:
                self.lbl_view_mode.Text = u"Perspective"
                self.badge_view_mode.Background = BRUSH_BADGE_PERSP
            else:
                self.lbl_view_mode.Text = u"Orthographic"
                self.badge_view_mode.Background = BRUSH_BADGE_ORTHO

            self.lbl_eye_pos.Text = u"Vị trí Camera: X={:.2f}m  Y={:.2f}m  Z={:.2f}m".format(
                info["x_m"], info["y_m"], info["z_m"]
            )

            if info.get("error"):
                self.lbl_notice.Text = info["error"]
                self.btn_to_perspective.Visibility = Visibility.Collapsed
                self.pnl_notice.Visibility = Visibility.Visible
            elif not is_persp:
                self.lbl_notice.Text = u"Đang ở Orthographic (W/S Zoom, A/D/Q/E Pan). Nên chuyển Perspective để đi xuyên 3D."
                self.btn_to_perspective.Visibility = Visibility.Visible
                self.pnl_notice.Visibility = Visibility.Visible
            else:
                self.pnl_notice.Visibility = Visibility.Collapsed
        elif info.get("error"):
            self.lbl_notice.Text = info["error"]
            self.btn_to_perspective.Visibility = Visibility.Collapsed
            self.pnl_notice.Visibility = Visibility.Visible


def _close_existing_windows():
    try:
        app = Application.Current
        if app is None:
            return
        for win in list(app.Windows):
            if getattr(win, "Title", "") == "3D WASD Navigator - WeBIM":
                win.Close()
    except Exception:
        pass


def main():
    global HUD_WINDOW, CAPTURE_ENABLED
    active_uidoc = revit.uidoc
    if active_uidoc is None:
        forms.alert(u"Không tìm thấy dự án Revit nào đang mở.", title="3D WASD Navigator")
        return

    view = active_uidoc.ActiveView
    if not isinstance(view, DB.View3D) or view.IsTemplate:
        forms.alert(
            u"Vui lòng mở một View 3D trước khi chạy công cụ 3D WASD.",
            title="3D WASD Navigator"
        )
        return

    _close_existing_windows()
    CAPTURE_ENABLED = True
    HUD_WINDOW = WasdHudWindow("ui.xaml", view)
    HUD_WINDOW.show()


if __name__ == "__main__":
    main()
