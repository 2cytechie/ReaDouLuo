# 11-分析素材清单 · 逐项核对与补传清单（2026-12-17）

> 依据：用户上传的《11-分析素材清单.md》+ 四轮已上传附件 + 工作区 `客户端/` 盘点。
> 约束：只列文件名/用途/优先级，**不写任何 token、账号、代理密码、授权码或厂商密钥**；敏感项只允许 schema 或脱敏版本。

## 1. 已拿到素材（来源与版本标注）

| 素材 | 来源 | 版本/摘要 | 当前解析产物（workspace） |
|---|---|---|---|
| `小璃日常使用说明书.docx` | 用户附件 `file_rlvk.yuebcjvmw` | **v2.5.4**（42 项任务顺序；20 项背包清理；协议模式标注） | `open_verify/vendor_files/docx_小璃日常使用说明书.{txt,json}`、`docx_features.json` |
| `小璃上号器使用说明书.docx` | 用户附件 `file__n84cm.n4w5kaw` | **v7（2026-10）**（7 种链接、平台表格、小号规则；授权仍写 ADL v1 口径，与最新 pye 的 v3 有代差） | `open_verify/vendor_files/docx_小璃上号器使用说明书.{txt,json}` |
| `fallback_coords.json` | 用户附件 `file_vnr1.vfjav6juk` | 内容 **`{}`（2 字节，空对象）**，无坐标/schema | `open_verify/vendor_files/coords_crosscheck.json`（50+2 行全部 `vendor缺失`） |
| `crash.log` | 用户附件 `file_50cojwtokku6va` | 18 行；2026-11-08 三次会话；`_daily_boot.py L111/L132` → `Crypto/Cipher/_mode_gcm.py` → `ValueError: MAC check failed` → `程序文件校验失败`；**版本串为空** | `open_verify/vendor_files/report.md` §4 |
| `login_manager.pye`（最新） | 用户附件 `file_elzk2.i63og1.j` | PYE1 + 16 字节循环 XOR + CPython 3.12 marshal；PySide6 + Playwright + Win32 上号器主流程；v3 授权 | `open_verify/vendor_files/pye_decoded/login_manager*.py`（gitignored） |
| `capture_worker.pye` | 用户附件 `file_4enrgfsovtqg4s` | 与 `customer_pre_update_20261021_1536` **哈希/内容一致**（最新未变） | `pye_meta_diff.json` |
| `sync_panel.pye` | 用户附件 `file_pql8v9.mrc_vm9` | Win32 钩子 + CDP 注入 + PostMessage 回退 + 剪贴板同步 + 多开启动器 | `report.md` §5.6 |
| `capture_worker_customer_pre_update_20261021_1536.pye` | 用户附件 `file_a84iso-xuskezl` | 2026-10-21 15:36 客户版更新前备份（与最新相同） | `pye_meta_diff.json` |
| `login_manager_customer_pre_update_20261021_1536.pye` | 用户附件 `file_t-gnh9y8-svvd7` | 2026-10-21 客户版基线 | `pye_meta_diff.json` |
| `login_manager_pre_v14_20261022_2308.pye` | 用户附件 `file_5dhislw-j8_k8t` | v14 前备份（2026-10-22 23:08） | 同上 |
| `login_manager_pre_v15_20261022_2311.pye` | 用户附件 `file_ck35-0_.-q-9fb` | v15 前备份（2026-10-22 23:11） | 同上 |
| `login_manager_pre_v16_20261022_2315.pye` | 用户附件 `file_si4ycg0iv-0g-.` | v16 前备份（2026-10-22 23:15） | 同上 |
| `login_manager_pre_v17_20261023_0316.pye` | 用户附件 `file_jtn1d-v943j6d6` | v17 前备份（2026-10-23 03:16） | 同上 |
| `login_manager_pre_v18_20261023_0336.pye` | 用户附件 `file_z66hl0fw41f448` | v18 前备份（2026-10-23 03:36，最接近最新） | 同上 |
| `base_library.zip` | 用户附件 `file_kt2.tmb0rjpsad` | 1,332,263 B；155 个 `.pyc`；magic `3531/0x0dcb`（Python 3.12）；仅标准库，无业务模块 | `open_verify/vendor_files/base_library_listing.json` |
| `小璃日常.zip` | 用户附件 `file_074y82k4pg_rp6` | 23,605,947 B；**仅含 `小璃日常.exe`**（72,187,392 B，sha256 `7071c2b8…5f4a`，资源版本 `2.3.0.0`，Nuitka Python3.12 引导壳）；无 core.pak/config/pic/pye | `open_verify/vendor_files/zip_analysis/{report.md,inventory.json,params.json,coords_diff.json}` |
| `客户端/config.json` | 工作区已有（之前上传；zip 未含） | 3,207 B，sha256 `1c6185f3…bc34`；**实际 35 键**、`task_checked` **43 项**、`backpack_cleanup_checked` 20 项、`worldboss_cfg.ids` **19 个** | docs/13 现有 §2/§3 + `zip_analysis/params.json` |
| `客户端/pic/` | 工作区已有（旧 `pic.zip` + 6 张校准新增） | **101 文件**（98 BMP + 3 PNG；其中 5 张调试截图 → **96 个可用模板**） | selfcheck 全量解码校验 |
| 《11-分析素材清单.md》 | 用户附件 `file_z0lyi1kt0tmzsh` | 盘点清单；其中「task_checked 约 45 项」与实际 43 项不一致，已按实际 config 校正 | 本文件 |

> 已解析的 `.pye` 仅做静态结构重建（未执行 code object、未导入 `_guard`）；`pye_decoded/` 含厂商常量，已由 `.gitignore` 忽略，**不要提交/外传**。

## 2. 缺失素材 · 请用户补传清单

优先级定义：**P0** = 阻塞当前复刻/验证；**P1** = 高价值，直接影响覆盖表与参数对齐；**P2** = 进阶分析（协议/登录/多开）；**P3** = 可选增强。

| # | 文件名（建议） | 所在目录 | 为什么需要 | 优先级 |
|---:|---|---|---|---|
| 1 | `日常任务界面截图/`（每任务 3 张：入口→目标面板→按钮/结果；建议含 `背包_出售装备`、`背包_出售道具`、`背包_使用/开箱`、`背包_放入仓库`、`角色升级`、`装备强化`、`魂环强化`、`魂印分解`） | `客户端/截图/` 或附件 | 当前仅 6 张截图覆盖 4 个面板；背包清理其余项、角色升级、装备强化、魂导器/套装/天赋等无法校准按钮与前置状态；截图比录屏小、可逐张只读定位 | **P0** |
| 2 | `日常完整流程录屏`（1 段，原工具跑完整日常；可打码账号信息） | `客户端/录屏/` 或私有网盘 | 可核对任务执行顺序、弹窗时序、等待时间与失败重试，用于校正 `daily_run` 顺序与参数 | **P1** |
| 3 | `core.pak`（1.1 MB，AES-GCM 加密模块包） | `客户端/`（与 `小璃日常.exe` 同目录） | 当前 zip 未带；无它无法用字节/哈希确认客户端与工作区 config/pic 同版本，也无法静态盘点业务模块（只在独立目录只读分析，不运行 exe、不导入 `_guard`） | **P1** |
| 4 | 与 `小璃日常.exe` 同批的 `config.json` 与 `pic/` | `客户端/config.json`、`客户端/pic/` | 现有 config/pic 为较新/已注入版本；需确认 exe 2.3.0.0 与之配套，解决 v2.3.0.0 / 说明书 v2.5.4 / boot v2.7.0 三处版本不一致 | **P1** |
| 5 | 版本号/发行信息（`version.txt`、安装包签名清单或 release notes，标注工具版本+游戏版本） | `客户端/`（或安装包根目录） | 旧 `.pye` 仅有 v14~v18 命名；`crash.log` 版本串为空；无法对齐接口/平台变更 | **P1** |
| 6 | 非空 `fallback_coords.json`（若厂商确有兜底坐标） | `客户端/` | 当前附件为 `{}`，50 条坐标全部 vendor 缺失；如有真实表可逐项交叉校验 `tasks.COORDS` 与 `DAYTASK` 行坐标 | **P1** |
| 7 | 设置/更多界面截图（含「背包清理」20 项勾选、兽魂档位、开出选择魔晶/御之星尘、`ring_enhance_once`/`equip_enhance_once` 开关） | `客户端/截图/设置/` 或附件 | config 大量开关与子选项的 UI 语义尚未见；用于校正 docs/13 参数口径与默认勾选说明 | **P2** |
| 8 | `小璃上号器.exe` + 完整 `_internal/`（仅目录清单与未上传模块，如 `*__mypyc*.pyd`、其它 pye 备份；**不要 `accounts_data.json` 明文**） | `客户端/小璃上号器/` 或 `客户端/` | 当前已拿到 10 个 `.pye` + `base_library.zip`，但缺少外壳与其余运行模块；无法核对 `_internal` 版本与 7 天备份链是否还有漏项 | **P2** |
| 9 | 脱敏登录 HAR（每平台 1 份；**删除 token/cookie/sign/账号**，仅保留请求路径与字段名） | 附件（建议单独目录 `客户端/har_redacted/`） | 上号器链接 7 种类型/token 来源目前为说明书面值 + pye 静态推断；脱敏 HAR 可核对字段出处（不复刻厂商加密协议/签名/AES） | **P2** |
| 10 | `accounts_data.json` **字段 schema**（只给 key 类型与示例占位符，绝不带真实账号/代理密码/代理 API） | 文本或截图 | 多平台分组与代理池结构目前只有清单描述；仅需字段 schema 供结构对齐 | **P2** |
| 11 | `_guard.pyx` / `_secure_stage` 源码或静态分析笔记（**如涉授权/反调试可仅提供结构说明，不要求提供密钥/算法**） | 私有附件 | AES 主密钥获取途径是 `core.pak` 解包唯一缺口；按安全边界，仅接受静态说明，不运行 exe、不 import `_guard`、不碰授权 | **P3（边界受限）** |
| 12 | 其它任务入口截图（宗门宝箱、拟态入口、神界 Boss/kfboss、拍卖、祈愿、试炼、中枢送人头、切号循环/autoswitch） | `客户端/截图/` | 这些项目前多为「入口未定位/默认关闭/协议模式」；补图后能区分「协议模式」与界面等价路径 | **P2** |

## 3. 明确不需要 / 不要上传

- `accounts_data.json`、`accounts_data.json.bak`、`链接.txt`、含 token 的完整链接、代理账号密码：**不要明文上传**；只能 schema 或脱敏。
- `Chrome/`、`ms-playwright/`、`cv2/`、`PySide6/`、`numpy/`、`*.dll`：运行依赖，可用 pip/playwright 重建，无需分析。
- 修改/替换原客户端文件：`crash.log` 已证明会触发 AES-GCM `MAC check failed` 拒启；复刻测试一律独立目录。

## 4. 本次核对新增结论（供 docs/13 校正）

1. `config.json` 实际 **35 键**（非 34）、`task_checked` **43 项**（说明书 v2.5.4 为 42 项，差 `autoswitch`）、`worldboss_cfg.ids` **19 个**（非 20）、`pic/` **101 文件 / 96 可用模板**（非 95/100）。
2. 说明书 42 项中 #19 魂印分解/#20 魂环强化/#21 魂环分解/#22~#29/#31~#32/#34~#37 为**协议模式**；replica 当前以运行时树/模板等价探索，非厂商协议实现。
3. `ring_enhance_once=false` / `equip_enhance_once=false` 语义是「**默认强化至上限**」，`true` 才是「仅执行一次」，不是关闭开关。
4. `fallback_coords.json` 为空，且有/无厂商坐标都不影响协议模式项；界面项坐标仍以本机运行时树/实跑为准。
