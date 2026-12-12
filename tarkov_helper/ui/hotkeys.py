"""Global hotkeys via Win32 RegisterHotKey. Owner: UI worker.

ANTI-CHEAT: this uses RegisterHotKey + WM_HOTKEY only. No keyboard hooks
(SetWindowsHookEx / pynput / keyboard), no input is ever sent to the game.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

MOD_ALT = 0x1
MOD_CONTROL = 0x2
MOD_SHIFT = 0x4
MOD_WIN = 0x8
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "shift": MOD_SHIFT, "alt": MOD_ALT,
         "win": MOD_WIN, "meta": MOD_WIN, "super": MOD_WIN}
_NAMED = {"space": 0x20, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
          "backspace": 0x08, "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E,
          "home": 0x24, "end": 0x23, "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
          "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28}


def parse_hotkey(text: str) -> tuple[int, int]:
    """'Ctrl+Shift+H' -> (modifiers, virtual-key). MOD_NOREPEAT is NOT included.
    Raises ValueError for unparsable strings or when no modifier is given."""
    parts = [p.strip() for p in (text or "").split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"hotkey needs a modifier and a key: {text!r}")
    mods = 0
    key = parts[-1].lower()
    for p in parts[:-1]:
        m = _MODS.get(p.lower())
        if m is None:
            raise ValueError(f"unknown modifier {p!r} in {text!r}")
        mods |= m
    if len(key) == 1 and key.isalpha():
        vk = ord(key.upper())
    elif len(key) == 1 and key.isdigit():
        vk = ord(key)
    elif key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    elif key in _NAMED:
        vk = _NAMED[key]
    else:
        raise ValueError(f"unknown key {parts[-1]!r} in {text!r}")
    return mods, vk


class _Filter(QAbstractNativeEventFilter):
    def __init__(self, owner: "GlobalHotkeys"):
        super().__init__()
        self._owner = owner

    def nativeEventFilter(self, event_type, message):
        try:
            if bytes(event_type) == b"windows_generic_MSG":
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self._owner._dispatch(int(msg.wParam))
        except Exception:
            pass
        return False, 0


class GlobalHotkeys(QObject):
    triggered = Signal(str)                       # hotkey name
    registration_failed = Signal(str, str, str)   # name, hotkey text, reason

    _ID_BASE = 0x5A00

    def __init__(self, app=None, parent=None):
        super().__init__(parent)
        self._ids: dict[int, str] = {}
        self._next = self._ID_BASE
        self._filter: _Filter | None = None
        self._app = app
        self._user32 = ctypes.windll.user32 if sys.platform == "win32" else None
        if self._user32 is not None:
            self._user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            self._user32.RegisterHotKey.restype = wintypes.BOOL
            self._user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            self._user32.UnregisterHotKey.restype = wintypes.BOOL
            if app is not None:
                self._filter = _Filter(self)
                app.installNativeEventFilter(self._filter)

    @property
    def available(self) -> bool:
        return self._user32 is not None

    def register(self, name: str, text: str) -> bool:
        if not text:
            return False
        try:
            mods, vk = parse_hotkey(text)
        except ValueError as exc:
            self.registration_failed.emit(name, text, str(exc))
            return False
        if self._user32 is None:
            self.registration_failed.emit(name, text, "global hotkeys are only supported on Windows")
            return False
        hid = self._next
        if not self._user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
            err = ctypes.GetLastError() if hasattr(ctypes, "GetLastError") else 0
            self.registration_failed.emit(name, text, f"already in use by another program (error {err})")
            return False
        self._next += 1
        self._ids[hid] = name
        return True

    def register_all(self, hotkeys: dict[str, str]) -> None:
        self.unregister_all()
        for name, text in hotkeys.items():
            self.register(name, text)

    def unregister_all(self) -> None:
        if self._user32 is not None:
            for hid in list(self._ids):
                self._user32.UnregisterHotKey(None, hid)
        self._ids.clear()

    def close(self) -> None:
        self.unregister_all()
        if self._filter is not None and self._app is not None:
            self._app.removeNativeEventFilter(self._filter)
            self._filter = None

    def _dispatch(self, hotkey_id: int) -> None:
        name = self._ids.get(hotkey_id)
        if name:
            self.triggered.emit(name)
