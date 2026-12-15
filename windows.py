import ctypes
from ctypes import wintypes as W
from pathlib import Path, PureWindowsPath
from typing import NamedTuple

user = ctypes.WinDLL("user32", use_last_error=True)
kernel = ctypes.WinDLL("kernel32", use_last_error=True)


def api(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


foreground = api(user, "GetForegroundWindow", W.HWND)
root_window = api(user, "GetAncestor", W.HWND, W.HWND, W.UINT)
window_at = api(user, "WindowFromPoint", W.HWND, W.POINT)
client_rect = api(user, "GetClientRect", W.BOOL, W.HWND, ctypes.POINTER(W.RECT))
to_screen = api(user, "ClientToScreen", W.BOOL, W.HWND, ctypes.POINTER(W.POINT))
cursor_pos = api(user, "GetCursorPos", W.BOOL, ctypes.POINTER(W.POINT))
set_cursor = api(user, "SetCursorPos", W.BOOL, ctypes.c_int, ctypes.c_int)
set_foreground = api(user, "SetForegroundWindow", W.BOOL, W.HWND)
window_process = api(user, "GetWindowThreadProcessId", W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
is_visible = api(user, "IsWindowVisible", W.BOOL, W.HWND)
is_window = api(user, "IsWindow", W.BOOL, W.HWND)
window_title = api(user, "GetWindowTextW", ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
open_process = api(kernel, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
process_name = api(kernel, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD,
                   W.LPWSTR, ctypes.POINTER(W.DWORD))
close_handle = api(kernel, "CloseHandle", W.BOOL, W.HANDLE)
get_style = api(user, "GetWindowLongPtrW", ctypes.c_ssize_t, W.HWND, ctypes.c_int)
set_style = api(user, "SetWindowLongPtrW", ctypes.c_ssize_t, W.HWND, ctypes.c_int, ctypes.c_ssize_t)
position_window = api(user, "SetWindowPos", W.BOOL, W.HWND, W.HWND, ctypes.c_int, ctypes.c_int,
                      ctypes.c_int, ctypes.c_int, W.UINT)
show_window = api(user, "ShowWindow", W.BOOL, W.HWND, ctypes.c_int)
register_hotkey = api(user, "RegisterHotKey", W.BOOL, W.HWND, ctypes.c_int, W.UINT, W.UINT)
unregister_hotkey = api(user, "UnregisterHotKey", W.BOOL, W.HWND, ctypes.c_int)
get_message = api(user, "GetMessageW", ctypes.c_int, ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
post_message = api(user, "PostThreadMessageW", W.BOOL, W.DWORD, W.UINT, W.WPARAM, W.LPARAM)
thread_id = api(kernel, "GetCurrentThreadId", W.DWORD)
key_state = api(user, "GetAsyncKeyState", W.SHORT, ctypes.c_int)


class Rect(NamedTuple):
    x: int
    y: int
    right: int
    bottom: int

    @property
    def size(self):
        return self.right - self.x, self.bottom - self.y

    @property
    def center(self):
        return (self.x + self.right) // 2, (self.y + self.bottom) // 2

    def contains(self, point):
        x, y = point
        return self.x <= x < self.right and self.y <= y < self.bottom

    def offset(self, x, y):
        return Rect(self.x + x, self.y + y, self.right + x, self.bottom + y)

    def grab(self):
        from PIL import ImageGrab

        return ImageGrab.grab(bbox=self, all_screens=True)


def enable_dpi():
    set_dpi = api(user, "SetProcessDpiAwarenessContext", W.BOOL, W.HANDLE)
    set_dpi(ctypes.c_void_p(-4))


def pointer():
    point = W.POINT()
    if not cursor_pos(ctypes.byref(point)):
        raise RuntimeError("Cette partie du chat de 3DXChat est masquée.")
    return point.x, point.y


def at(point):
    return root_window(window_at(W.POINT(*point)), 2)


def client(hwnd):
    rectangle, point = W.RECT(), W.POINT()
    if not client_rect(hwnd, ctypes.byref(rectangle)) or not to_screen(hwnd, ctypes.byref(point)):
        return None
    return Rect(point.x, point.y, point.x + rectangle.right, point.y + rectangle.bottom)


def process(hwnd, *, full_path=False):
    pid = W.DWORD()
    window_process(hwnd, ctypes.byref(pid))
    handle = open_process(0x1000, False, pid.value)
    if not handle:
        return None
    try:
        size = W.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        if process_name(handle, 0, name, ctypes.byref(size)):
            return (name.value if full_path else PureWindowsPath(name.value).name.lower()), pid.value
    finally:
        close_handle(handle)
    return None


GAME_TITLES = {"3dxchat": "3DXChat", "match3d": "Match3D Reborn"}


def matches_game(hwnd, game):
    # Both Unity clients use 3DXChat.exe. Never use the launcher or select
    # a different game just because it happens to be in the foreground.
    if not hwnd or game not in GAME_TITLES:
        return False
    title = ctypes.create_unicode_buffer(256)
    window_title(hwnd, title, len(title))
    expected = GAME_TITLES[game].casefold()
    if title.value.strip().casefold() != expected:
        return False
    identity = process(hwnd, full_path=True)
    if not identity:
        return False
    exe = Path(identity[0])
    if exe.name.lower() != "3dxchat.exe":
        return False
    try:
        with (exe.parent / "3DXChat_Data" / "app.info").open(encoding="utf-8-sig") as info:
            info.readline(256)
            return info.readline(256).strip().casefold() == expected
    except (OSError, UnicodeError):
        return False


def game_window(game="3dxchat", current=None):
    matches = []
    callback_type = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    enum_windows = api(user, "EnumWindows", W.BOOL, callback_type, W.LPARAM)

    @callback_type
    def collect(hwnd, _):
        if is_visible(hwnd) and matches_game(hwnd, game):
            matches.append(hwnd)
        return True

    enum_windows(collect, 0)
    active = foreground()
    if active in matches:
        return active
    if current in matches:
        return current
    return matches[0] if len(matches) == 1 else None


def capture(hwnd, rectangle):
    points = [rectangle.center, (rectangle.x, rectangle.y),
              (rectangle.right - 1, rectangle.bottom - 1)]
    if foreground() != hwnd or any(at(point) != hwnd for point in points):
        raise RuntimeError("La zone du chat doit être visible au premier plan.")
    return rectangle.grab()


def place_overlay(hwnd, rectangle):
    style = get_style(hwnd, -20)
    set_style(hwnd, -20, (style | 0x08000000 | 0x80) & ~0x40000)
    position_window(hwnd, ctypes.c_void_p(-1), rectangle.x, rectangle.y, *rectangle.size, 0x0010)


def show_overlay(hwnd, rectangle):
    place_overlay(hwnd, rectangle)
    show_window(hwnd, 4)


def hotkeys(queue, keys=((1, ord("C")), (2, ord("R")))):
    current = thread_id()
    enabled = [token for token, key in keys if register_hotkey(None, token, 0x4003, key)]
    queue.put(("hotkeys", (current, enabled)))
    message = W.MSG()
    try:
        while get_message(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == 0x0312:
                queue.put(("hotkey", message.wParam))
    finally:
        for token in enabled:
            unregister_hotkey(None, token)


class Mouse(ctypes.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG), ("data", W.DWORD),
                ("flags", W.DWORD), ("time", W.DWORD), ("extra", W.WPARAM)]


class Key(ctypes.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", W.WPARAM)]


class InputData(ctypes.Union):
    _fields_ = [("mouse", Mouse), ("key", Key)]


class Input(ctypes.Structure):
    _fields_ = [("type", W.DWORD), ("data", InputData)]


send_input = api(user, "SendInput", W.UINT, W.UINT, ctypes.POINTER(Input), ctypes.c_int)


def inject(hwnd, inputs):
    if foreground() != hwnd or any(key_state(key) < 0 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
        raise RuntimeError("Le jeu a perdu le premier plan ou une touche est encore enfoncée.")
    events = (Input * len(inputs))(*inputs)
    if send_input(len(inputs), events, ctypes.sizeof(Input)) != len(inputs):
        raise RuntimeError("Windows a bloqué la saisie. Vérifie que le jeu et l’outil ont les mêmes droits.")


def move_pointer(hwnd, point):
    if foreground() != hwnd:
        raise RuntimeError("3DXChat a perdu le premier plan.")
    if at(point) != hwnd:
        raise RuntimeError("Cette partie du chat de 3DXChat est masquée.")
    if not set_cursor(*point) or pointer() != point or at(point) != hwnd:
        raise RuntimeError("Cette partie du chat de 3DXChat est masquée.")


class ChatPointer:
    """Keep track only of movements initiated by the current chat action."""
    def __init__(self, hwnd, transport):
        self.hwnd = hwnd
        self.transport = transport
        self.origin = self.last = None

    def move(self, point, *, click=False, right=False):
        win = self.transport
        current = win.pointer()
        if (self.last is not None and current != self.last) or win.mouse_held():
            self.origin = self.last = None
            raise RuntimeError("Action interrompue par un mouvement de souris.")
        if self.origin is None:
            self.origin = current
        self.last = point
        if right:
            win.click(self.hwnd, point, right=True)
        elif click:
            win.click(self.hwnd, point)
        else:
            win.move_pointer(self.hwnd, point)

    def restore(self):
        origin, last = self.origin, self.last
        self.origin = self.last = None
        win = self.transport
        try:
            if (origin is not None and origin != last and win.foreground() == self.hwnd
                    and not win.mouse_held() and win.pointer() == last):
                win.set_cursor(*origin)
        except (RuntimeError, OSError):
            pass  # Cursor restoration must never turn a successful send into a failure.


def mouse_held():
    return any(key_state(key) < 0 for key in (0x01, 0x02, 0x04, 0x05, 0x06))


def click(hwnd, point, *, right=False):
    if mouse_held():
        raise RuntimeError("Action interrompue par un mouvement de souris.")
    move_pointer(hwnd, point)
    flags = (8, 16) if right else (2, 4)
    inject(hwnd, [Input(0, InputData(mouse=Mouse(0, 0, 0, flag, 0, 0))) for flag in flags])


def enter(hwnd):
    inject(hwnd, [Input(1, InputData(key=Key(13, 0, flag, 0, 0))) for flag in (0, 2)])


def type_text(hwnd, text):
    # Unicode input keeps private replies out of the system clipboard/history.
    encoded = text.encode("utf-16-le")
    keys = []
    for index in range(0, len(encoded), 2):
        unit = int.from_bytes(encoded[index:index + 2], "little")
        for flag in (4, 6):
            keys.append(Input(1, InputData(key=Key(0, unit, flag, 0, 0))))
    inject(hwnd, keys)
