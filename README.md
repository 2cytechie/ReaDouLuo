# ReaDouLuo

复刻「斗罗大陆 H5」类辅助工具的两条能力线：

- **上号器（login → 直连链接）**：平台账号浏览器登录 → 抓 `token/time/sign` → 拼成可直开进游戏的直连链接。
- **日常（图像驱动）**：拿直连链接开窗进游戏 → OpenCV 模板匹配点击 → 自动做日常任务。

> 仅用于**本人有权控制**的账号；游戏自动化通常违反用户协议，风险自担。
> 不内嵌厂商密钥、不绕过授权、不做反检测规避。

## 快速开始

```bash
pip install -r requirements.txt
python -m playwright install chromium
python -m replica.console.server                  # 控制台 GUI：http://127.0.0.1:8765/（首页与「设置 → 授权」）
python -m replica.cli license machine-code        # 查看本机机器码（CLI 等价入口）
python -m replica.cli catalog                     # 看平台目录/可驱动平台
python -m replica.cli open --file 链接.txt --keep  # 打开直连链接
python -m replica.cli daily --file 链接.txt --calibrate out.png   # 日常：验证自动进游戏
```

> 授权激活 / 续期 / 换机与错误提示见 [docs/14-授权使用说明.md](docs/14-授权使用说明.md)。

> ⚠️ 日常的模板图片（`客户端/pic` 的 95 张 bmp）**不在此仓库**（游戏素材+体积）。请自备，
> 或改 `replica/daily/matcher.py` 的 `PIC_DIR`。详见 [HANDOFF.md](HANDOFF.md) §2 / §11。

## 文档

- **[HANDOFF.md](HANDOFF.md)** — 项目交接文档：架构、状态、踩坑、坐标表、TODO。**接手请先读它。**
- `docs/` — 逆向与复刻全部文档（`docs/README.md` 为索引）。
- `replica/README.md` — 上号器复刻细节。

## 目录

```
replica/   源码（cli / 上号器 / 日常引擎）
docs/      逆向与复刻文档
HANDOFF.md 交接文档
```

## 合规

见 [HANDOFF.md](HANDOFF.md) §1。直连链接 / token 是登录凭据，勿外传。
