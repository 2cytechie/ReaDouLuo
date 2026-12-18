"""本地 Web 控制台（标准库 http.server + 原生 HTML/CSS/JS）。

入口：python -m replica.gui
"""
from .server import VERSION, main

__all__ = ["VERSION", "main"]
