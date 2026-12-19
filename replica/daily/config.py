"""日常运行配置：从 config.json 读取可调参数（如模板匹配阈值 sim / task_checked）。"""
import contextlib
import json
import os
import sys
import threading
import time
from functools import lru_cache

DEFAULT_SIM = 0.85

_FILE_LOCKS = {}
_FILE_LOCKS_GUARD = threading.Lock()


@contextlib.contextmanager
def config_lock(path, timeout=5.0):
    """config.json 跨线程/跨进程写锁：避免更多设置与消费账本/拍卖账本并发读改写互相覆盖。"""
    key = os.path.abspath(str(path))
    with _FILE_LOCKS_GUARD:
        th = _FILE_LOCKS.setdefault(key, threading.RLock())
    with th:
        lockp = key + ".lock"
        acquired = False
        deadline = time.time() + timeout
        while True:
            try:
                fd = os.open(lockp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode("ascii", "ignore"))
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(lockp) > 15.0:
                        os.unlink(lockp)
                        continue
                except OSError:
                    pass
                if time.time() >= deadline:
                    break
                time.sleep(0.05)
            except OSError:
                break
        try:
            yield
        finally:
            if acquired:
                try:
                    os.unlink(lockp)
                except OSError:
                    pass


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


def candidate_paths():
    """config.json 候选路径：REPLICA_CONFIG_PATH 环境变量优先，其次 exe 同级/内置的 客户端/config.json 与 config.json。"""
    out = []
    env_path = os.environ.get("REPLICA_CONFIG_PATH", "").strip()
    if env_path:
        out.append(env_path)
    roots = candidate_roots()
    out.extend(os.path.join(root, "客户端", "config.json") for root in roots)
    out.extend(os.path.join(root, "config.json") for root in roots)
    return out


_CANDIDATES = tuple(candidate_paths())


def config_path(candidates=None):
    """返回实际可读取的 config.json 路径（无则 None）。"""
    for path in (candidates if candidates is not None else candidate_paths()):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return path
    return None


@lru_cache(maxsize=1)
def _load_config_cached(candidates_key):
    for path in candidates_key:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def load_config():
    return _load_config_cached(_CANDIDATES)


def load_config_with_path(candidates=None):
    """返回 (config_dict, path_or_None)，不污染默认缓存。"""
    for path in (candidates if candidates is not None else candidate_paths()):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data, path
    return {}, None


def sim_threshold(default=DEFAULT_SIM):
    try:
        v = float(load_config().get("sim", default))
    except (TypeError, ValueError):
        return default
    return v if 0 < v <= 1 else default
