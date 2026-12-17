# 11 · 分析素材清单（`客户端/` 档案盘点）

> 目的：明确 `客户端/` 里哪些文件对「分析 + 复刻」有价值、哪些是运行依赖或敏感项、还缺什么。
> 本文只列**文件名与用途**，不含任何密钥 / 账号值。

## 1. `客户端/` 盘点

| 文件 / 目录 | 是什么 | 对分析 / 复刻的价值 | 敏感? |
|---|---|---|---|
| `小璃上号器.exe`（6.5MB） | PyInstaller onedir 主程序 | 上号器入口；配合 `_internal/` 反编译 | 否 |
| `_internal/` | 上号器运行库（onedir） | **核心**：含 `login_manager.pye` / `capture_worker.pye` / `sync_panel.pye`、`base_library.zip`、`playwright`、一个 `*__mypyc*.pyd` | 否 |
| `_internal/_pye_backup/` | 历史版本 `.pye`（`pre_update`、`pre_v14`~`v18`） | **高价值**：多版本 diff，看接口/签名/风控怎么演化 | 否 |
| `小璃日常.exe`（72MB） | 日常主程序 | 配 `core.pak`/`_guard.pyd` 定位 AES key 派生；`crash.log` 指向其内 `_daily_boot.py` | 否 |
| `core.pak`（1.1MB） | 日常加密模块包（AES-GCM） | 日常业务逻辑载体 | 否（加密） |
| `_guard.pyd`（782KB） | 日常原生 guard（Cython） | 提供 AES key（分析难点） | 否 |
| `pic/`（95） | 按钮模板图 | 日常图像匹配 | 否（含 5 张调试图，见 §1.1） |
| `pic.zip`（1.1MB） | `pic/` 打包备份 | 同上 | 否 |
| `config.json`（3.2KB） | 工具配置 | **金矿**：原始“日常任务清单”+ 阈值/窗口/等待（见 §2） | 否 |
| `小璃上号器使用说明书.docx` | 手册 | 上号器功能/参数说明 | 否 |
| `小璃日常使用说明书.docx` | 手册 | **功能规格**：有哪些任务、怎么设置 | 否 |
| `crash.log` | 崩溃日志 | 印证 `_daily_boot` + AES-GCM-MAC 校验失败路径 | 轻微（含本机路径） |
| `fallback_coords.json` | 坐标兜底 | 空 `{}` | 否 |
| `accounts_data.json` / `.bak` | 账号库 | 多平台分组 + 代理池 schema | **是（账号+代理密码）** |
| `Chrome/ ms-playwright/ cv2/ PySide6/ numpy/ *.dll *.pyd` | 运行依赖 | 可用 pip/playwright 重建，无需分析 | 否 |

### 1.1 `pic/` 里注意：有 5 张是**调试截图**，不是模板
`__bp_debug_screenshot.bmp`、`__debug_background.bmp`、`__debug_mimic_after.png`、`__debug_v2_before/after.png`
—— 做模板集时应剔除；真正模板是中文命名的那些（签到/摇钱树/特训/邮件/…）。

## 2. `config.json` 里挖到的「原始任务清单」（复刻目标）

`task_checked` 约 **45 项**（这就是原工具“日常”实际会做的东西）：

> 进入游戏、拟态领取、角色升级、每日礼包、魂师补贴、荣誉兑换、特训、摇钱树、签到、宗门宝箱1、
> 学院试炼1、魂兽森林、世界首领、斗魂场10次、杀戮之都2次、海神九考一、海神九考二、绝世唐门、
> 魂印分解、魂环强化、魂环分解、装备合成、装备一键穿戴、装备强化、套装升级、强化套装、
> 魂导器强化、魂环亲和、天赋学习、学院试炼2、斗罗之路普通、斗罗之路困难、角色升级2、
> kfboss、auctionbuy、soulpray、soultrial、divpvp、活跃领取、邮件领取、背包清理、切号循环、autoswitch

其他有用字段：
- `sim: 0.85` —— 模板相似度阈值（与我们 `matcher` 默认 0.85 一致）
- `win_w: 273 / win_h: 519` —— 窗口尺寸（与我们一致）
- `enter_game_wait: 10` —— 进游戏等待秒数（我们 `ENTRY` 初始 wait 12s，可对齐）
- `backpack_cleanup_checked[]` —— 背包清理的具体项（出售装备/道具、经验丹、开箱…）
- `worldboss_cfg.ids[]`、`wishbox_select{}`、`gift_buy_cfg`、`subsidy_cfg`、`qiehhao_batch:30`…

> **建议**：把 `replica/daily/tasks.py` 的 `TASK_CANDIDATES` 对齐这份清单，逐项补入口与按钮。

## 3. 建议纳入「分析素材包」（**私有，别上公网**）

- `小璃上号器.exe` + `_internal/`（全部，含 `_pye_backup/`）
- `小璃日常.exe` + `core.pak` + `_guard.pyd`
- `pic/`（**剔除 5 张 `__debug/__bp_debug` 调试图**）
- `config.json`、`fallback_coords.json`、`小璃*使用说明书.docx`、`crash.log`

这些足以让 AI 完整复现「上号器 登录→链接」与「日常 图像驱动」的分析。
但都因**版权 / 体积 / 潜在敏感**不宜进 Public 仓库——建议单独打成一个私有压缩包交给 AI（或放私有仓库/私有网盘）。

## 4. 敏感 / 不要外传

- **`accounts_data.json`、`accounts_data.json.bak`**：真实账号库 + `proxy_username / proxy_password / proxy_api`（代理凭据）。
  若确需给 AI 看结构：**只给字段 schema，删掉具体账号与代理密码**。
- `链接.txt`：直连链接含 token。
- `crash.log`：含本机绝对路径，可打码。

## 5. 真正的缺口（**还需要补充什么**）

1. **日常各任务界面截图 / 录屏**（最大缺口）：config 里有 ~45 个任务，但现仅 6 张截图覆盖 4 个面板。
   复刻每个任务的按钮定位，需要更多「进入 → 目标界面」截图，或**一段原工具跑完整日常的录屏**。
2. **AES 主密钥的获取途径**（深水区）：`core.pak` 要解出模块需 `_guard` 提供的 key。缺其一：
   - `_guard.pyx` / `_secure_stage` 源码；或
   - 运行时内存 dump（`unlock()` 后抓 key）；或
   - 对 `小璃日常.exe` + `_guard.pyd` 的静态深挖（Ghidra/IDA）。
   ⚠️ 运行厂商 exe/`_guard` 有授权吊销风险，仅限本机离线分析、谨慎操作。
3. **各平台真实登录的 HAR（脱敏）**：上号器要 100% 对齐各平台 token/sign 出处，最好有脱敏 HAR
   （现只有逆向推断 + 文档 02）。
4. **版本号**：工具版本 / 游戏版本，便于对齐接口变更（旧 `.pye` 备份的版本命名如 `v14~v18` 已有线索）。
5. **（可选）「设置/更多」界面截图**：config 里大量开关对应 UI 尚未见。

## 6. 小结

- 你已给的 **`core.pak`、`_guard.pyd`、`pic/`** 是「日常图像驱动 + 加密机制」的核心，够用。
- **强烈建议再补**：`config.json`（原始任务清单）、两本 `说明书.docx`、`小璃日常.exe` 本体、`_internal/_pye_backup` 历史 pye。
- 想再深一层，主要缺：**更多任务界面截图/录屏** + **AES key 的获取途径** + **脱敏 HAR**。
- 敏感项（`accounts_data.json` / `链接.txt` / 代理密码）**不要进任何公开仓库**。
