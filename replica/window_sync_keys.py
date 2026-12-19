"""Windows 虚拟键码 → DOM key/code 映射（供同步器 CDP Input 注入使用）。"""
from __future__ import annotations

_VK = {
    0x08: ("Backspace", "Backspace"), 0x09: ("Tab", "Tab"), 0x0D: ("Enter", "Enter"),
    0x10: ("Shift", "ShiftLeft"), 0x11: ("Control", "ControlLeft"),
    0x12: ("Alt", "AltLeft"), 0x1B: ("Escape", "Escape"), 0x20: (" ", "Space"),
    0x25: ("ArrowLeft", "ArrowLeft"), 0x26: ("ArrowUp", "ArrowUp"),
    0x27: ("ArrowRight", "ArrowRight"), 0x28: ("ArrowDown", "ArrowDown"),
    0x2D: ("Insert", "Insert"), 0x2E: ("Delete", "Delete"),
    0x30: ("0", "Digit0"), 0x31: ("1", "Digit1"), 0x32: ("2", "Digit2"),
    0x33: ("3", "Digit3"), 0x34: ("4", "Digit4"), 0x35: ("5", "Digit5"),
    0x36: ("6", "Digit6"), 0x37: ("7", "Digit7"), 0x38: ("8", "Digit8"),
    0x39: ("9", "Digit9"),
}
for _c in range(0x41, 0x5B):
    _ch = chr(_c)
    _VK[_c] = (_ch.lower(), "Key" + _ch)
for _n in range(1, 13):
    _VK[0x6F + _n] = (f"F{_n}", f"F{_n}")
for _c, _k, _code in (
        (0xBA, ";", "Semicolon"), (0xBB, "=", "Equal"), (0xBC, ",", "Comma"),
        (0xBD, "-", "Minus"), (0xBE, ".", "Period"), (0xBF, "/", "Slash"),
        (0xC0, "`", "Backquote"), (0xDB, "[", "BracketLeft"),
        (0xDC, "\\", "Backslash"), (0xDD, "]", "BracketRight"),
        (0xDE, "'", "Quote")):
    _VK[_c] = (_k, _code)


def vk_name(vk):
    return _VK.get(int(vk or 0), ("", ""))
