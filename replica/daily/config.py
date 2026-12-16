"""日常运行配置：从 config.json 读取可调参数（如模板匹配阈值 sim）。"""
import json
import os
from functools import lru_cache

DEFAULT_SIM = 0.85

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CANDIDATES = (
    os.path.join(_ROOT, "客户端", "config.json"),
    os.path.join(_ROOT, "config.json"),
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
