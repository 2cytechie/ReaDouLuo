"""日常运行配置：从 config.json 读取可调参数（如模板匹配阈值 sim）。"""
import json
import os
import sys
from functools import lru_cache

DEFAULT_SIM = 0.85


def candidate_roots():
    """应用根目录候选：PyInstaller 打包后优先 exe 所在目录，其次内置资源目录/仓库根。"""
    roots = []
    if getattr(sys, "frozen", False):
        roots.append(os.path.dirname(os.path.abspath(sys.executable)))
    roots.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    out = []
    for r in roots:
        if r and r not in out:
            out.append(r)
    return out


_CANDIDATES = tuple(
    os.path.join(root, "客户端", "config.json") for root in candidate_roots()
) + tuple(
    os.path.join(root, "config.json") for root in candidate_roots()
)


@lru_cache(maxsize=1)
def load_config():
    for path in _CANDIDATES:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def sim_threshold(default=DEFAULT_SIM):
    try:
        v = float(load_config().get("sim", default))
    except (TypeError, ValueError):
        return default
    return v if 0 < v <= 1 else default
