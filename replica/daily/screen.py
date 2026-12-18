"""屏幕截图与图片加载（Unicode 路径安全）。"""
import cv2
import numpy as np


async def capture(page):
    """抓取当前视口（按 CSS 像素输出，保证高 DPI 屏下仍与 273×519 模板同尺度），返回 BGR ndarray。"""
    try:
        png = await page.screenshot(type="png", scale="css")
    except TypeError:
        png = await page.screenshot(type="png")
    arr = np.frombuffer(png, np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def load_image(path):
    """按字节读 + imdecode，兼容中文路径（cv2.imread 在 Windows 不支持 unicode 路径）。"""
    data = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def save_image(path, img):
    """Unicode 安全写图（cv2.imwrite 在 Windows 对中文路径会静默失败）。"""
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise IOError("cv2.imencode 失败")
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return path