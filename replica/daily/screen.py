"""屏幕截图与图片加载（Unicode 路径安全）。"""
import cv2
import numpy as np


async def capture(page):
    """抓取当前游戏画面并归一化为 273×519 逻辑图（BGR ndarray）。

    纯净模式下按 canvas 实际显示区域（可能 1.5x/2x 或居中留边）裁剪并缩放到 273×519，
    从而所有模板始终在逻辑坐标空间匹配；点击时再由 pure_view 映射回窗口屏幕坐标。
    """
    try:
        png = await page.screenshot(type="png", scale="css")
    except TypeError:
        png = await page.screenshot(type="png")
    arr = np.frombuffer(png, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("截图 PNG 解码失败（未返回有效画面）")
    try:
        from .. import pure_view
        st = await pure_view.get_state(page)
        if st and st.get("pure") and st.get("canvasFound"):
            box = pure_view.crop_resize_box(st, img.shape[1], img.shape[0],
                                            pure_view.LOGICAL_W, pure_view.LOGICAL_H)
            if box:
                x0, y0, x1, y1 = box
                crop = img[y0:y1, x0:x1]
                if crop.shape[1] != pure_view.LOGICAL_W or crop.shape[0] != pure_view.LOGICAL_H:
                    crop = cv2.resize(crop, (pure_view.LOGICAL_W, pure_view.LOGICAL_H),
                                      interpolation=cv2.INTER_AREA)
                return crop
    except Exception:
        pass
    return img


def load_image(path):
    """按字节读 + imdecode，兼容中文路径（cv2.imread 在 Windows 不支持 unicode 路径）。"""
    data = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def save_image(path, img):
    """Unicode 安全写图（cv2.imwrite 在 Windows 对中文路径会静默失败）。"""
    if img is None:
        raise ValueError("保存图片失败：图像为空")
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise IOError("cv2.imencode 失败")
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return path