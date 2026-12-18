# ReaDouLuo 云端分析包 · 说明

> 这是从 `D:/斗罗大陆` 精简出来的**分析/复刻包**，供云端 AI 分析并继续复刻本项目。
> 已剔除运行时依赖、超大可执行文件、以及敏感凭据。未压缩约十几 MB（原始客户端 1.3G）。

## 一、内容结构

```
ReaDouLuo_bundle/
├── 分析包说明.md            ← 本文件
├── MANIFEST.txt             ← 全部文件清单 + 大小
├── project/                 ← 【本项目代码 + 文档】（复刻的主体）
│   ├── replica/             ← 上号器(登录→链接) + 日常(图像匹配) 源码
│   ├── docs/                ← 逆向与复刻文档 01~11（只讲机制，不含密钥）
│   ├── HANDOFF.md           ← 交接文档：架构/状态/踩坑/坐标/TODO【先读】
│   ├── README.md
│   ├── requirements.txt
│   └── links.example.txt    ← 脱敏的链接格式示例
├── client_artifacts/        ← 【原厂工具的关键分析素材】（用于理解/逆向）
│   ├── shanghao_上号器/     ← login_manager.pye / capture_worker.pye / sync_panel.pye
│   │                           + base_library.zip + mypyc.pyd + _pye_backup(历史版本) + 小璃上号器.exe
│   ├── richang_日常/        ← core.pak(AES-GCM 模块包) + _guard.pyd(供密钥的原生 guard)
│   ├── pic/                 ← 按钮模板图（已剔除 5 张 __debug/__bp_debug 调试截图）
│   ├── config.json          ← 🔥 原工具完整「日常任务清单」(~45 项) + 阈值/窗口/等待
│   ├── fallback_coords.json
│   ├── crash.log            ← 印证 _daily_boot + AES-GCM-MAC 校验
│   └── manuals/             ← 小璃上号器/日常 使用说明书.docx（功能规格）
└── tooling/                 ← 我们写的分析小工具
    ├── decode_pye.py        ← PYE1 + XOR 解密 → marshal
    ├── dis_pyc.py           ← xdis 反汇编 .pyc
    ├── extract_consts.py    ← 提取 code 常量
    ├── pyinstxtractor_ng.py ← 解 PyInstaller onedir
    └── daily_loader.txt / guard_scan.txt / impl_strings.txt ← 分析笔记
```

## 二、建议的阅读/上手顺序（给云端 AI）

1. `project/HANDOFF.md`（交接总览）→ `project/docs/README.md`（索引）→ `project/docs/11-分析素材清单.md`。
2. 复刻「上号器」：`project/docs/02`(登录/API) + `docs/08`(上号器复刻) + `project/replica/{platforms,browser_capture,links}.py`
   + `tooling/decode_pye.py` 解 `client_artifacts/shanghao_上号器/*.pye`。
3. 复刻「日常」：`project/docs/10`(日常复刻，含坐标表) + `project/replica/daily/*`
   + `client_artifacts/config.json`(任务清单) + `client_artifacts/pic/`(模板)。
4. 想深挖「日常」加密：`docs/07`(AES-GCM 机制) + `client_artifacts/richang_日常/{core.pak,_guard.pyd}`。

## 三、未包含 / 为什么

| 未包含 | 原因 |
|---|---|
| `小璃日常.exe`（69M） | 体积大。`core.pak` 的解密 key 由 `_guard.pyd` 提供（见 docs/07），主体逻辑在 core.pak；如需动态抓 key 再单独提供此 exe |
| `Chrome/`(366M) `ms-playwright/`(417M) `cv2/`(112M) `PySide6/` `numpy/` 及各种 `.dll/.pyd` | 纯运行时依赖，可 `pip install -r requirements.txt` + `playwright install chromium` 重建 |
| `_internal/` 的其余库、`小璃上号器.exe_extracted/`(23M)、`pye_decoded/`(9M) | 解包产物/库，非必需 |
| **`accounts_data.json` / `.bak`** | **敏感**：真实账号库 + 代理账号密码，绝不可上传云端/公开 |
| `链接.txt` | 含真实 token，替换为脱敏的 `links.example.txt` |

## 四、⚠️ 合规与敏感

- 本包含原厂工具的**二进制/加密产物**（.exe/.pye/core.pak/_guard.pyd），仅用于**本人授权范围内的分析复刻**；
  上传到云端前请确认符合该云服务条款与当地法律；建议**私有**处理，勿公开分发。
- 不要在本包基础上伪造/延长/破解厂商授权；不要运行厂商 `_guard`（有授权吊销风险）。
- `config.json` 只含设置与 id，无账号；如另需账号库结构，**只给字段、删掉账号与代理密码**。

## 五、复刻的下一步（缺口）

- **日常各任务界面截图/录屏**（最大缺口）：`config.json` 列了 ~45 个任务，但现只有 6 张截图覆盖 4 个面板；
  复刻每个任务的按钮定位需要更多界面截图或一段原工具跑日常的录屏。
- 想解 `core.pak`：需从 `_guard.pyd`（及 `小璃日常.exe`）拿到 AES key（docs/07 给了机制，key 未公开）。
- 各平台真实登录的**脱敏 HAR** 可让上号器的 token/sign 对齐更准。
