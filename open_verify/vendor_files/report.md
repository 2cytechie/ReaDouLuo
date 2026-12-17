# 小璃（ReaDouLuo / 斗罗大陆H5）新上传厂商文件静态分析报告

> 分析范围：`.attachments/` 下 14 个新上传文件（只读）。所有产物仅写入 `open_verify/vendor_files/`。
> 约束：未联网；未执行任何解码后的 `.pye` 代码对象、未执行 `base_library.zip` 内字节码；未修改 docs 或 replica 代码；文中不出现真实 token / 授权码 / 厂商加密盐与密钥，链接中的 `token=` 一律脱敏为 `***`。
> 机器可读产物：`docx_*.json`、`docx_features.json`、`coords_crosscheck.json`、`pye_meta.json`、`pye_meta_diff.json`、`base_library_listing.json`、`decoded_source_filenames.txt`；解码结构重建源码在 `pye_decoded/`（被 `.gitignore` 的 `pye_decoded/` 规则忽略）。

---

## 0. 文件清单与分析结论速览

| 文件（原始上传名） | 大小 | SHA-256 前 16 位 | 解析结论 |
|---|---:|---|---|
| `file_rlvk.yuebcjvmw_小璃日常使用说明书.docx` | — | — | 小璃日常 v2.5.4，完整功能/42 项任务顺序/参数/流程（见 §2.1） |
| `file__n84cm.n4w5kaw_小璃上号器使用说明书.docx` | — | — | 小璃上号器 v7（2026-10），功能/流程/7 种链接/小号规则/变更（见 §2.2） |
| `file_vnr1.vfjav6juk_fallback_coords.json` | 2 B | `{}` | **空 JSON 对象 `{}`，0 条坐标**，无可交叉核对数据（见 §3） |
| `file_50cojwtokku6va_crash.log` | 18 行 | — | `_daily_boot.py` AES-GCM 校验失败：`MAC check failed` → `程序文件校验失败`（见 §4） |
| `file_kt2.tmb0rjpsad_base_library.zip` | 1,332,263 B | — | PyInstaller 标准库包：155 个 `.pyc`，magic 3531（CPython 3.12），无业务模块（见 §6） |
| `file_4enrgfsovtqg4s_capture_worker.pye` | 795,551 B | `3670fa79288d9edb` | PYE1 解码成功，222 个 code object，Playwright 抓包模块（见 §5.5） |
| `file_a84iso-xuskezl_capture_worker_customer_pre_update_20261021_1536.pye` | 795,551 B | `3670fa79288d9edb` | **与上一文件字节完全相同**（SHA-256 一致） |
| `file_elzk2.i63og1.j_login_manager.pye` | 623,514 B | `5ae63f9f151fa3f2` | PYE1 解码成功，540 个 code object，最新上号器主程序（含 v14–v28/会游/七兔等补丁） |
| `file_t-gnh9y8-svvd7_login_manager_customer_pre_update_20261021_1536.pye` | 457,124 B | `251a317afddbb1f6` | 416 code objects，基线版（ADL 授权 + 七兔/畅玩小号/独立缓存目录补丁） |
| `file_5dhislw-j8_k8t_login_manager_pre_v14_20261022_2308.pye` | 457,138 B | `85c425b026c9fd55` | 416 code objects，仅 ADL 日志/硬件码小改 |
| `file_ck35-0_.-q-9fb_login_manager_pre_v15_20261022_2311.pye` | 485,002 B | `47de647ce4b99d79` | 439 code objects，加入 v14 补丁（猪猪游/旋风玩黄金极速协议版） |
| `file_si4ycg0iv-0g-._login_manager_pre_v16_20261022_2315.pye` | 485,012 B | `b206e62d8efe12d1` | 439 code objects，仅七兔平台名改为「-协议版」 |
| `file_jtn1d-v943j6d6_login_manager_pre_v17_20261023_0316.pye` | 487,513 B | `6b9ea0f12dd8d150` | 444 code objects，加入 v16 平台重排（普通在前、协议版置底） |
| `file_z66hl0fw41f448_login_manager_pre_v18_20261023_0336.pye` | 504,029 B | `e602ec3e09e44656` | 454 code objects，加入 v17 畅玩-青春极速服-协议版 |
| `file_pql8v9.mrc_vm9_sync_panel.pye` | 211,065 B | `9b47ec8f8191dc47` | 177 code objects，同步器面板（CDP 输入同步 + 多开启动器 + 账号树） |

---

## 1. 解析方法与工具

- `.docx`：`zipfile` + `xml.etree` 直接解析 `word/document.xml`，保留段落与表格（工具 `tools/parse_docx.py`）。输出 `docx_*.txt`、`docx_*.json`；`tools/docx_features.py` 从文本再抽取结构化任务/参数/链接类型/变更表 → `docx_features.json`。
- `fallback_coords.json`：直接读取；`tools/coords_crosscheck.py` 以 **AST 静态解析** `replica/daily/tasks.py`（不 import 项目模块）提取 `COORDS`、`ACTIVITY_TABS`、`DAYTASK_TABS`、`DAYTASK_TASK_ENTRIES`、`DAYTASK_ENTRY_POINT` 后逐项比对。
- `.pye`：`tools/pye_lib.py`、`tools/pye_analyze.py`、`tools/pye_strings.py`、`tools/pye_diff.py`。仅 `marshal.loads` 还原 code object 并读取 `co_*` 元数据/常量/名称/行号表；不调用、不 exec、不 import 任何解码结果。
- `base_library.zip`：`zipfile` 列举 + 读取每个成员前 2 字节检查 pyc magic；不执行。

---

## 2. `.docx` 使用说明书完整解析

### 2.1 小璃日常使用说明书（v2.5.4）

- 运行环境：Windows；压缩包 `小璃全套_v2.5.4.7z`；两个程序：`小璃日常.exe`（日常挂机）、`小璃上号.exe`（批量登录/生成链接）。
- 明确说明：自带浏览器内核，无需安装 Python/Chrome；建议解压到短路径（如 `C:\ADL\`、`D:\ADL\`），路径 >260 字符可能报错；火绒/360 可能误报。
- 授权方式（v2.5.4）：**授权码登录**（不再账号密码），窗口显示只读设备码（可复制），一码可绑定设备数由管理员设置；主界面顶部显示授权状态与剩余时长；退出在右上角。

#### 2.1.1 功能清单

1. **日常活跃**：按编号顺序执行 **42 项**日常任务（签到、特训、摇钱树、副本、强化、邮件等）。
2. **中枢玩法**：中枢 BOSS 挑战、中枢拍卖（跨服一口价）、中枢送人头（自动参战）。
3. **神魂玩法**：神魂祈愿（只用免费次数与祈愿令）、神魂试炼（进图即退 / 打满本场）。
4. **批量多开**：一次打开多个游戏窗口，按分组自动切号、循环挂机。
5. **窗口同步器**：主控窗口操作实时同步其余窗口，支持点击、拖动、滚轮、键盘同步（后台注入，不抢焦点）。
6. **游戏倍速**：1～150 倍游戏内加速；「应用」对全部已开窗口生效，新开窗口自动携带；「还原」恢复 1 倍。
7. **背包清理**：自动出售、使用道具、开箱、装备入库等 **20 个清理项**（勾选第 36 项任务后生效）。
8. **物品整理**：多账号中枢养成物品自动交易集中到一个目标账号（**双方均需游戏 VIP6**，同服/跨服可交易；目标单选 + 源账号多选 + 类别多选；可作为中枢任务挂接，全部窗口任务完成后自动运行）。
9. **物品统计**：对已开窗口背包统计汇总，输出 **5 个 Sheet 的 Excel**：魂核统计、中枢统计、背包统计、物品总统计、区服总统计；仅统计"可赠送"道具（物品 VO 的 `present` 为真且配置表 `canGive=1`），覆盖背包、仓库、魂核。
10. **定时挂机**：每日自动启动/停止时间（主界面勾选「定时」生效；每日各触发一次；关机/睡眠/锁屏不生效）。
11. 其他实用功能：物品整理/统计之外，说明还列出中枢拍卖、中枢送人头、神魂祈愿、神魂试炼（见任务表 #38–#41）。

#### 2.1.2 任务执行顺序（说明书右栏 42 项，按编号顺序执行）

| # | 任务项 | 作用/机制说明（说明书原文要点） |
|---:|---|---|
| 1 | 进入游戏 | 自动通过链接登录；创建角色界面自动创角；掉线弹窗自动确认并刷新重进直至主城 |
| 2 | 拟态领取 | 自动领取拟态修炼累积挂机经验奖励 |
| 3 | 角色升级（一） | 进入角色界面，用经验池/经验丹升级 |
| 4 | 每日礼包购买 | 商城购买每日礼包；默认仅买金币价与免费的前两个，不耗钻；当天未刷新跳过 |
| 5 | 魂师补贴购买 | 活动福利—魂师补贴；用青春斗罗币买周卡/月卡；限时币与永久币分开算，不足跳过 |
| 6 | 荣誉兑换 | 「更多设置—荣誉兑换」勾选物品后用荣誉值兑换 |
| 7 | 特训（免费） | 每日自动完成 1 次大师定制免费特训 |
| 8 | 摇钱树（免费招财） | 仅在免费招财冷却结束时自动招财一次，不消耗钻石 |
| 9 | 签到 | 每日签到；断签可开「花钻石自动补签」，默认关闭 |
| 10 | 宗门宝箱领取（一） | 自动领取宗门宝箱、宗门馈赠等 |
| 11 | 学院试炼（一） | **协议模式**自动挑战最高可挑战层，完成一场后返回主城 |
| 12 | 魂兽森林 | 勾选年份或神境后循环「选择年份—挑战—退出」，默认挑战 12 次 |
| 13 | 世界首领（猎魂森林） | **协议模式**挑战世界首领，仅攻击无归属怪；归属他人自动换目标 |
| 14 | 斗魂场 10 次 | 自动完成每日 10 次挑战 |
| 15 | 杀戮之都 2 次 | **协议模式**循环完成当日剩余次数；可开「进入后立即退出」 |
| 16 | 海神九考（一） | **协议模式**单人进入挑战 1 次后退出回城，不购买次数、不耗钻 |
| 17 | 海神九考（二） | 同 #16 再挑战一次 |
| 18 | 绝世唐门挑战 | **协议模式**重打已通关最高一关；未解锁自动跳过 |
| 19 | 魂印分解 | **协议模式**一键分解纳物袋中全部可分解魂印，高品质魂印自动保留 |
| 20 | 魂环强化 | **协议模式**批量强化全部已穿戴魂环至上限，升阶环自动跳过 |
| 21 | 魂环分解 | **协议模式**一键分解背包内全部无星魂环，高品质魂环自动保留 |
| 22 | 装备合成 | **协议模式**品质 3（紫）/4（橙）同 ID 装备三合一；不足 3 件跳过；新服自动启用备用合成协议一次跑完全部可合成材料 |
| 23 | 装备一键穿戴 | **协议模式**对全部角色逐个执行一键穿戴，仅在评分更高时替换 |
| 24 | 装备强化 | **协议模式**按角色顺序强化装备，材料耗尽自动停止 |
| 25 | 套装升级（锻造） | **协议模式**自动升级套装部位，材料不足跳过 |
| 26 | 强化套装（锻造） | **协议模式**按当前可强化等级强化套装 |
| 27 | 魂导器强化 | **协议模式**强化魂导器（红尘庇护/审判之剑/瀚海乾坤），材料不足停止 |
| 28 | 魂环亲和（武魂） | **协议模式**提升武魂魂环亲和度 |
| 29 | 天赋学习（一键满级） | **协议模式**对 5 名角色逐一枚举武魂/魂环/通用三页签，一键学满可学天赋 |
| 30 | 学院试炼（二） | 同 #11 再完成一场 |
| 31 | 斗罗之路（普通） | **协议模式**挑战普通难度最新关卡；已通关则重打一关旧关卡 |
| 32 | 斗罗之路（困难） | **协议模式**挑战困难难度最新关卡；已通关跳过 |
| 33 | 角色升级（二） | 同 #3 再执行一轮 |
| 34 | 活跃领取 | **协议模式**领取每日必做面板全部活跃任务奖励及累计活跃度奖励 |
| 35 | 邮件领取 | **协议模式**一键领取全部邮件附件；背包空间不足自动跳过 |
| 36 | 背包清理 | **协议模式**按「更多设置—背包清理」勾选项执行入库/出售/使用 |
| 37 | 神界Boss | **协议模式**进入跨服 BOSS 地图按勾选顺序挑战；发现归属已是别人立即退出换下一只 |
| 38 | 中枢拍卖 | 跨服拍卖一口价抢购，页面内自循环检测，可买即刻发送协议（见 §2.1.5） |
| 39 | 神魂祈愿 | 只用免费次数与祈愿令，不耗金币；祈愿后自动关闭结算界面（见 §2.1.6） |
| 40 | 神魂试炼 | 固定选左图进入；可「进入后立即退出」刷次数或打满本场（见 §2.1.6） |
| 41 | 中枢送人头 | 自动进入神界中枢战场，按设置购买复活、选城参战、阵亡协议复活，循环至次数用完（见 §2.1.7） |
| 42 | 切号循环 | 批量多账号：分批开窗→执行任务→关窗→下一批，无限循环直至手动停止（见 §2.1.4） |

> 说明书写明：标注「协议模式」的项目通过游戏底层通信完成，**速度快且不依赖画面识别**。
> 另有主界面左栏「检测浏览器 / 批量打开勾选 / 批量关闭窗口 / 打开上号器 / 物品统计」，中栏「窗口列表 / 同步器主控下拉 / 定时 / 启动脚本 / 停止脚本 / 倍速 / 运行日志」，右栏「任务清单（含自定义扩展任务）/ 更多设置」。

#### 2.1.3 参数表（日常设置 + 背包清理）

| 参数/选项 | 默认/取值 | 说明 |
|---|---|---|
| 窗口大小 | 273×519（推荐） | 固定窗口，保证不同电脑画面识别一致 |
| 定时设置 | 启动/停止时间 | 主界面勾选「定时」后生效，每日各一次 |
| `进入游戏等待` | 10 秒 | 进入游戏后等待再执行下一项 |
| `批量开窗口数`（切号） | 30 | 本组不足有几个开几个，**不跨组补足** |
| 魂兽森林 | 年份多选 + 神境（天使/罗刹/海神） | 默认挑战 12 次，循环 选择年份—挑战—退出 |
| 世界首领 | 三个页签共 **19 只**（说明书口径） | 勾选挑战目标；与 config `worldboss_cfg.ids` 20 个口径不一致，见 §7 |
| 斗罗之路 | 保底打一关（可选） | 全通关账号也执行一次 |
| 角色升级 | 角色 1～5 多选 | 参与升级的角色 |
| 每日礼包 | 金币价+免费前两个；`允许购买钻石价档位` 默认关闭 | 未刷新自动跳过 |
| 魂师补贴 | 周卡/月卡勾选 | 青春斗罗币；限时币/永久币分开 |
| 签到 | 钻石补签默认关闭；可选「一次补完全部断签 / 每天仅补一条」 | — |
| 杀戮之都 | 进入后立即退出（可开关） | — |
| 神魂试炼 | 进入后立即退出（刷次数），默认关闭（=打满本场） | 按今日剩余次数自动跑满 |
| 强化 | 魂环强化/装备强化「仅执行一次」，**默认关闭（=强化至上限）** | `ring_enhance_once=false` 语义是"非仅一次"，不是"未启用" |
| `backpack_cleanup_checked` | 20 项（见下） | 勾选第 36 项「背包清理」后生效 |
| 兽魂档位 | 勾选「兽魂宝箱开启」后出现 | 可为每级宝箱选兽魂档位 |
| 开出物选择 | 魔晶 / 御之星尘 | 勾选「强化材料礼包开启」后可选 |
| 定时/多开建议 | 卡顿调小批量（30→10）、降低/关闭倍速 | FAQ 问题 8 |
| 存储 | 软件目录 `config.json` | 勾选项自动保存；删除即恢复默认 |
| 物品整理要求 | 目标+源账号均 VIP6 且在线 | 同服/跨服均可；源账号依次处理，失败跳过 |
| 倍速 | 1～150 | 应用后新窗口自动携带；过高可能卡顿/掉线 |

**背包清理 20 项（说明书原文顺序）**：
`出售装备、出售道具、经验丹使用、20钻石使用、金币使用、魂币使用、魂印使用、兽魂宝箱开启、强化材料礼包开启、幸运宝箱开启、兽魂礼包开启、材料宝箱开启、青春礼包使用、中枢随机箱开启、圣堂宝箱开启、威望宝箱开启、青春彩票使用、贡献使用、龙芝叶放入仓库、装备入库`

#### 2.1.4 UI 操作流程

1. **首次使用**：解压到短路径 → 双击 `小璃日常.exe` → 输入授权码（显示只读设备码）→ 登录进主界面。
2. **准备链接**：左栏窗口操作「打开上号器」→ 上号器登录并抓包生成链接 → 回日常点击「刷新」读取上号器生成的分组与链接；或手动添加/批量导入（格式 `账号名|链接` 或每行纯链接，纯链接自动命名 `导入_001`…）；分组可新建/重命名/删除/刷新/切换；链接可编辑/删除/全选/取消勾选。
3. **打开窗口**：选分组 → 勾选链接（可全选）→「批量打开勾选」→ 自带内核依次打开并自动整齐平铺；窗口固定 273×519；窗口列表显示账号、标题、状态；可刷新列表/批量关闭。
4. **勾选任务**：右栏「日常任务」勾选（新手全选）；中枢任务另有勾选（如挑战中枢boss）；按编号顺序执行。
5. **启动/停止**：确认进入游戏 → 绿色「启动脚本」→ 日志查看 → 红色「停止脚本」中断；首次建议 1～2 窗口试跑。
6. **切号循环**：勾选最后一项「切号循环」后无限循环：按批量数量（默认 30）开一批 → 跑勾选任务 → 关本批 → 下一批；**按分组分批、不跨组凑数**（组内不足有几个开几个；如设 14 有 18 个则分 14+4）；期间勿手动操作窗口/勿睡眠；卡顿调小批量。
7. **更多设置**：6 个选项卡——日常设置、刷怪设置、背包清理、物品整理、荣誉兑换、中枢设置。
8. **同步器**：批量打开 ≥2 窗口 → 中栏「同步器」选主控 →「开始同步」→ 把主控置前并正常操作 →「停止」；随时 ESC 紧急停止；后台注入不抢焦点；仅主控在前台时同步；主控窗口关闭则自动停止。
9. **物品整理**：全部参与账号窗口打开并进游戏 → 更多设置—物品整理 → 刷新账号列表（扫描在线窗口显示 VIP）→ 单选目标账号 + 勾选源账号 → 勾选交易物品类别（默认全选）→「开始整理」，依次邀请/锁定/双方确认；源账号依次处理失败跳过；也可作为中枢任务挂接。
10. **物品统计**：左栏「物品统计」→ 对已打开窗口背包统计 → 输出 5 Sheet Excel（见功能清单）。
11. **定时自动挂机**：更多设置—日常设置—定时启动/停止脚本设时间 → 主界面勾「定时」→ 每天到点自动启停；需开机、不锁屏/睡眠，软件关闭后不生效。
12. **每日速查（说明书原文流程）**：授权登录 → 链接过期时打开上号器生成并刷新 → 选分组/勾选/批量打开 → 右栏全选任务并按需调背包/中枢设置 → 需抢拍卖则提前刷新商品表并勾档位 → 启动脚本看日志 → 完成后批量关闭窗口或勾切号循环。

#### 2.1.5 中枢拍卖（任务 #38）细节

- 设置：更多设置—中枢设置—中枢拍卖卡片 →「刷新商品表」读取当前区服在售商品与价格档位 → 勾选档位（同物品不同价档独立）→ 设置调用频率 →「立即执行一次」或勾选任务 #38 随脚本执行。
- 商品清单**按区服分开保存**，切窗到别的区服勾选不串服。
- 调用频率：单位毫秒，区间内每轮随机取值；**默认 4～16ms**（约 60～250 轮/秒）；可设 100～300ms（约 3～10 轮/秒）；建议多账号 200～500ms 并错峰；两端相同=固定间隔；填反自动交换。
- 抢购逻辑：商品上架有 **60 秒保护期**；脚本在保护期结束前 **1 秒**开始尝试发送，服务端放行即命中；判据 **`bindEndType == 0` 可买**（不看 `state`）；同一商品持续发送直到成交或达上限；全部勾选商品成交后自动停止。
- 安全机制：检测到账号被禁拍（服务端惩罚）立即停止；拍卖被禁用立即停止；可调低频率；服务端有「拍卖惩罚」与「IP 惩罚」两级风控，同 IP 多账号高频有整体风控风险。

#### 2.1.6 神魂祈愿 / 神魂试炼（#39/#40）

- **神魂祈愿**：只使用免费次数与祈愿令，绝不消耗金币；每次前检查剩余免费次数与祈愿令，均为 0 跳过；祈愿后自动关闭结算界面；发送后回读确认额度确实减少，服务端未受理则停止；日志记录每次明细与最终剩余。
- **神魂试炼**：固定选左侧地图进入；「进入后立即退出（刷次数）」或「打满本场」（默认）；进图后持续战斗直到波次打满或停止推进；按今日剩余次数自动跑满，无需额外设次数；设置位于更多设置—日常设置「神魂试炼」卡片。

#### 2.1.7 中枢送人头（#41）与定时/倍速/同步/整理/统计

- **中枢送人头**：设置项：启用总开关、开始时购买复活（勾选+次数；不勾或 0 直接进战斗）、优先城池（随机 1～4 级 / 6 级龙眠之地 / 5 级龙神之塔）。流程：不在中枢战场自动打开（自动处理场景切换）→ 按需购买复活并回读确认 → 按优先城池选目标（6 级只去 6 级城；随机模式哪座在打去哪座）→ 自动寻路移动（跨图约 15～80 秒）→ 到达进攻 → 阵亡自动协议复活到**我方势力 2 级重生祭坛**（四势力通用，按当前角色势力判断）→ 胜利/城池归我方后找下一城 → 复活次数用完或中枢战斗结束停止。
- **同步器**：见上文 UI 流程；FAQ 强调至少 2 窗口、主控前台、ESC 紧急停止后重开；同步失败排查。
- **定时**：每日启动/停止各触发一次；电脑须开机、不锁屏/睡眠；软件关闭后不生效。
- **倍速**：1～150；须点「应用」；掉线说明倍数过高；「还原」恢复 1 倍。
- **物品整理/统计**：VIP6 要求；5 Sheet Excel；可赠送判据；覆盖背包/仓库/魂核。

#### 2.1.8 安全使用建议（说明书）

- 仅模拟人工点击，不修改游戏数据；辅助工具存在使用风险。
- 先 1～2 个小号熟悉流程再批量多开；涉及钻石开关保持默认关闭；拍卖高频功能多账号错峰 + 保守频率；运行中勿强行关机（先停脚本→关窗口→退出）；账号与链接为敏感数据，建议开机密码、勿随意外发软件文件夹；游戏更新异常及时更新版本。

---

### 2.2 小璃上号器使用说明书（v7，2026-10）

- 运行环境：Windows；主程序 `小璃上号器.exe`；另附 `ADL清除授权.exe`（删本机授权后重弹授权窗）。
- 定位：配套「小璃日常」的账号登录/抓包工具，只负责打开各平台登录页并抓取登录凭据生成「直连链接」；**不执行游戏内任何任务、不修改游戏数据**。
- 授权（文档口径）：首次弹「斗罗大陆H5上号器 · 授权」窗口：授权码输入 + 设备识别码只读 + 复制；验证通过进主界面；本机已授权则跳过；文档写「一码一机」、FAQ 提到 `ADLData\lic.dat`（注意：最新 pye 已替换为与日常共用的 v3 授权 `%PROGRAMDATA%\XLCore\v3\lic.core`，文档 v7 已过时，见 §7）。

#### 2.2.1 功能清单

- 多平台支持：文档称内置 **44 个平台入口**（4399、七里、熊猫、猪猪游、小叮当、E兔玩、KK玩、饺子、好游戏、畅玩等渠道服）。
- 批量登录抓包：多选账号、按并发数并行（默认并发 3），抓取 `token/time/sign`。
- 7 种直连链接格式可选（默认类型 2）。
- 小号指定进入：熊猫、KK玩白虎、小叮当、畅玩等多小号平台可按小号名/小号 ID/序号指定。
- 代理池：手动粘贴（每行 `host:port` 或 `host:port:user:pass`）与 API 自动提取（快代理等，可「提取」「测试代理」「查询IP额度」「添加白名单」）；用后删除可勾选；不配代理直连。
- 导出与去重：结果表格（序号、账号、生成时间、到期时间、直连链接、操作[复制/打开]）；导出 TXT 到导出目录；清空已生成链接（不删账号）。
- 窗口同步器：登录后从右栏「同步器」打开面板（同步主控→其余窗口；ESC 紧急停止）。
- 说明：链接有效期通常数小时至一天，以结果表「到期时间」为准；过期需重抓。平台下拉一次只能选一个平台，多平台需分批。

#### 2.2.2 链接类型（7 种）

| 类型 | 适用目标 |
|---|---|
| 类型1 · app.xxh5.z7xz.com | 官方 H5 直连，手机端常用 |
| 类型2 · 7tu7tu.com/dldl | 通用加速器直连（默认，兼容性最好） |
| 类型3 · dldl.50pk.com | 50pk 加速器 |
| 类型4 · 伊号 yihao8888.com | 伊号加速器 |
| 类型5 · 新玩加速器 | 新玩加速器 |
| 类型6 · 猪猪游加速器 | 猪猪游加速器 |
| 类型7 · 小童话加速器 | 小童话加速器 |

#### 2.2.3 平台备注/小号填写规则（说明书表格）

| 平台 | 备注 / 小号列填写内容 |
|---|---|
| 28-青春老板服 | 序号 1~10，指定第几个小号 |
| 熊猫系列 | 小号下拉框选择，或小号ID列填序号 |
| KK玩-白虎极速服 | 小号ID列填序号 |
| 小叮当系列 | 小号名列填要进入的小号名称 |
| 旋风玩系列 | 备注填游戏用户名 |
| 畅玩-青春绝世服 | 小号ID列填序号（如 3 = 第 3 个）；也可小号名列填名称 |
| 饺子-极速黄金版 | 小号名列填要点击的小号 |
| 好游戏-黄金雷神服 | 小号名列填要进入的小号 |
| 手游派-创世服 | 小号名列填要点击的小号 |
| 醉心-黄金极速服 | 备注填小号名 |
| 其他平台 | 备注可留空或自定义 |

**小号指定优先级（说明书）**：1) 小号名列（备注列）名称：精确 > 前缀 > 包含；2) 小号ID列序号（第 N 个，不是角色ID）；3) 都不填默认第 1 个；4) 序号超出总数取最后一个不报错。
**注意**：此优先级与 `capture_worker` 内畅玩 `_cwsel_pick_row` 实现顺序冲突（代码为 明确序号 > 纯数字名称当序号 > 名称精确 > 名称包含 > 第1行），见 §5.5 与 §7。

#### 2.2.4 上号器 UI / 操作流程

1. 启动 `小璃上号器.exe` → 首次授权窗口（复制设备码→填授权码→登录）→ 主界面（已授权跳过）。
2. 主界面：顶栏授权状态 + 平台下拉；左栏分组管理与代理池；中栏账号列表（账号/密码/备注/小号可编辑，底部双击空白行新增；「导入」TXT 每行 `账号,密码,备注`）；右栏抓包设置（链接类型、gid/pid、并发数、登录抓包生成链接/停止、结果表、运行日志、导出目录/导出为TXT/清空已生成链接/同步器/清除缓存）。
3. 分组：新建/改名（双击）/删除（至少保留一个分组）/切换。
4. 选择平台与链接类型（默认类型2；gid/pid 一般随平台自动带出）。
5. 配置代理（可选）：手动池 / API 提取 / 用后删除 / 测试代理 / IP 额度 / 添加白名单。
6. 勾选账号（全选/反选）→ 填备注/小号 → 设并发数（默认 3）→ 点「登录抓包生成链接」→ 日志实时（`▶ 开始处理：xxx`、`✓ 已生成链接`）→「停止」可中断；期间会弹真实浏览器窗口，勿手动操作/关闭。
7. 结果：复制/打开/导出TXT/清空已生成链接；链接过期重新抓。
8. 同步器：抓包完成后右栏「同步器」→ 自动加载已打开同步器窗口 → 主控下拉选择 →「开始同步」→「停止」/ESC 紧急停止。
9. 常见平台说明：
   - **畅玩-青春绝世服**：h5.xingyuyx.com；打开登录页→填账号密码→勾选同意协议（必须，软件自动勾）→点「登陆」→欢迎页点对应小号「进入游戏」→抓 token；小号行显示「小号①_1」「小号②_2」等；小号ID 填序号。
   - **熊猫系列**：使用「选择小号」弹窗，自动识别全部小号行，按小号ID或下拉框选择。
   - **七里 / 猪猪游 / 4399**：提供「协议版」入口（平台名带「-协议版」后缀），走底层通信直接换取 token，不打开浏览器；**协议版登录失败不回退浏览器（4399 除外）**，失败改用普通版。
10. 版本变更（文档附表）：v2 IP额度本地直通不再扣减；v3 修复代理测试/完善IP额度；v4 平台排序（普通在前、协议版垫底）；v5 新增会游-黄金神王服、平台扩至 44；v6 接入 ADL 授权码+设备绑定、移除主界面「用户」「到期」标签；v7 畅玩支持指定小号、主界面显示剩余授权时间、修复畅玩小号参数未传递。
11. 安全建议：账号密码本地加密存储；勿外发软件文件夹；链接含登录凭据勿外传/公开发布；代理选可信服务商。

---

## 3. `fallback_coords.json` 与 `replica/daily/tasks.py` 坐标交叉核对

### 3.1 结论

- 厂商文件 `file_vnr1.vfjav6juk_fallback_coords.json` 内容为 **2 字节 `{}`**（空 JSON 对象），**0 条坐标**、无 schema、无嵌套结构。
- 因此：**无任何可匹配项、无可计算坐标偏移（Δ 不可计算）、无厂家额外条目**；`replica/daily/tasks.py` 中的 50 个坐标条目全部为「vendor 缺失」。
- 检索全部解码 `.pye` 常量与 `docs/`、`replica/`，未发现对 `fallback_coords.json` 的引用；该文件更像占位/未导出的空兜底表，无法用于校准。
- 两份说明书也**未给出任何像素坐标**（仅给出统一窗口 273×519）；且大量任务标注为「协议模式」，不依赖图色识别，因此厂家坐标缺失不影响协议任务结论，但模板坐标仍需以本机实跑/运行时树为准。

### 3.2 逐项核对表（50 条坐标 + 2 条无按钮行）

| 表 | 键/序号 | replica 坐标 | vendor(fallback_coords) | 匹配 | Δ(dx,dy) | 状态 |
|---|---|---|---|---|---|---|
| COORDS | 活动福利 | (256, 166) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 拟态领取 | (135, 377) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 活跃礼盒关闭 | (187, 430) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 武魂 | (76, 503) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 背包 | (115, 499) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 更多 | (196, 500) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 猎魂森林 | (14, 195) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 斗魂场 | (16, 295) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 奖励弹窗X | (170, 263) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 奖励弹窗_使用 | (135, 336) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 活动_返回 | (31, 460) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 活动_摇钱树 | (129, 467) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 活动_特训 | (179, 468) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 活动_签到 | (222, 465) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 活动_关闭 | (254, 35) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 任务入口 | (16, 150) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 任务_返回 | (31, 460) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 任务_每日必做 | (85, 467) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 任务_限时活动 | (132, 467) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 任务_资源找回 | (176, 467) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 找回_返回 | (31, 460) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 重登录_确定 | (136, 292) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| COORDS | 面板关闭 | (254, 35) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| ACTIVITY_TABS | 摇钱树 | (129, 467) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| ACTIVITY_TABS | 特训 | (179, 468) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| ACTIVITY_TABS | 签到 | (222, 465) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TABS | 每日必做 | (85, 467) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TABS | 限时活动 | (132, 467) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TABS | 资源找回 | (176, 467) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no01_魂兽森林 | (207, 146) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no02_特训 | (207, 197) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no03_每日登录 | (207, 249) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no04_学院试炼 | (207, 146) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no05_杀戮之都 | (207, 197) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no06_神魂试炼 | (207, 249) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no07_斗魂场 | (207, 146) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no08_景阳山脉 | (207, 197) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no09_神界大陆 | (207, 249) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no10_绝世唐门 | (207, 146) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no11_祈愿 | (207, 197) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no12_购买魂卡招募礼包 | (207, 249) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no13_购买每日礼包 | (207, 146) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no14_每日强化 | (207, 197) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no15_海神九考 | (207, 249) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no16_魂环分解 | (207, 146) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no17_世界首领 | (207, 197) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no18_魂环强化 | (207, 249) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no19_猎魂塔 | (207, 300) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no20_挑战斗罗之路 | (207, 352) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES.action_xy | no21_每日消耗200钻 | (207, 276) | （空 `{}` 无条目） | 否 | 不可计算 | vendor缺失 |
| DAYTASK_TASK_ENTRIES | no22_宇宙星域 | —（红字需求行，无按钮） | （空 `{}` 无条目） | 否 | 不可计算 | no_action_coord |
| DAYTASK_TASK_ENTRIES | no23_神界中枢(图标文字待核对) | —（红字需求行，无按钮） | （空 `{}` 无条目） | 否 | 不可计算 | no_action_coord |

> 机器可读明细：`coords_crosscheck.json`（summary：`replica_coord_rows=50, matched=0, delta=0, vendor_missing=50, no_action_coord_rows=2, extra_in_vendor=[]`）。

---

## 4. `crash.log` 分析

原始日志共 18 行，仅一次异常栈 + 三次会话启动标记：

```text
Traceback (most recent call last):
  File "D:\客户使用\_daily_boot.py", line 111, in install
  File "D:\客户使用\Crypto\Cipher\_mode_gcm.py", line 567, in decrypt_and_verify
  File "D:\客户使用\Crypto\Cipher\_mode_gcm.py", line 508, in verify
ValueError: MAC check failed

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "D:\客户使用\_daily_boot.py", line 132, in main
  File "D:\客户使用\_daily_boot.py", line 114, in install
RuntimeError: 程序文件校验失败，请重新下载完整安装包

===== 会话启动 2026-11-08 12:44:54 | 版本  | PID 11812 =====
===== 会话启动 2026-11-08 12:48:27 | 版本  | PID 13568 =====
===== 会话启动 2026-11-08 12:51:20 | 版本  | PID 24660 =====
```

**提取与结论**：

- 路径/模块：`D:\客户使用\_daily_boot.py`（日常启动/引导脚本）、`Crypto.Cipher._mode_gcm`（PyCryptodome AES-GCM）；部署目录 `D:\客户使用\`。
- 异常链路：`_daily_boot.main`（L132）→ `install`（L111/L114）→ AES-GCM `decrypt_and_verify` → `ValueError: MAC check failed` → 被包装为 `RuntimeError: 程序文件校验失败，请重新下载完整安装包`。
- 含义：日常客户端分发产物存在**文件完整性校验（AES-GCM 认证解密/校验）**；任何被修改的文件、截断/损坏下载，或加解密环境异常都会触发 MAC 校验失败并拒绝启动。这与 `_guard_boot.py`、授权/看门狗、`_XL_load_hotfix` 等描述互相印证：日常是"引导器校验/解密后再加载业务"的形态。
- 会话头 `版本  ` 为空（未写入版本串）；后三次启动（2026-11-08 12:44/12:48/12:51）没有 traceback，可能保持进程存活或走另一路径，日志未提供更多线索。
- 与本次 pye 的关系：`_daily_boot.py` 不在本次上传的 `.pye` 中；上号器与日常共用 v3 授权体系（见 §5.3/5.4，`XLCore\v3\lic.core`、`_guard_syncfix.py` 同源），而 `crash.log` 反映的是日常侧引导校验失败，属于"不要篡改/替换日常安装文件"的直接证据；对复刻的启示是**不要修改原客户端文件**，复刻以独立脚本/独立目录运行。
- 无 token/账号/敏感凭据泄漏；路径为中文客户目录。

---

## 5. `.pye` 系列解码与版本分析

### 5.1 格式逆向与解码方法（可复现）

文件布局（10 个 `.pye` 全部一致）：

```text
offset 0..3   : b"PYE1"                       (4 字节明文 magic)
offset 4..    : ciphertext = plaintext XOR keystream
keystream[i]  = KEY[i % 16]                   (16 字节固定循环 XOR，作用于 file[4+i])
KEY           = 5a3ca719 e2774b91 0dc366f0 288e53b4   (16 bytes, 10 个文件通用)
plaintext     = CPython 3.12 marshal(code object)     (无压缩；加载后为 <module> code object)
```

- 关键点/踩坑：**文件头 `[4:20]` 不是密钥**，而是用固定 KEY 加密后的第一段明文（marshal code-object 头部：`e3` + 5 个 `int32` 字段 `argcount/posonly/kwonly/stacksize/flags` + `f3 <len:4> co_code`，其中大多数字节为 0）。因此 `[4:20]` 在各文件间仅 `stacksize` 低字节不同（capture/sync 为 `8b`，login_manager 为 `83`，`0x8b^0x8e=5`、`0x83^0x8e=13`）。若误把 `[4:20]` 当密钥从 offset 20 解密，会得到"看起来像 marshal 但少量字节周期性错 0x05/0xe3"的假明文（例如字符串 `localStorage` 变成 `localStorabe`）。
- 推导方式：以 CPython 3.12 code-object 头部结构为约束，解出 KEY 首字节 `0x5a`（`b[4]^0xe3`）、`KEY[13]=0x8e`（使 `stacksize` 为小整数），得到候选 KEY；用同一 KEY 验证全部 10 个文件 `marshal.loads` 成功，确认 KEY 固定。
- 版本判定：`base_library.zip` 全部 pyc magic = **3531 (0x0DCB)** = CPython 3.12；解密后 code object 在 CPython 3.13 中可被 `marshal.loads` 正常加载（3.12→3.13 向前兼容读取成功），模块级/嵌套 code object 的 `co_filename` 均为 `D:\ADL\adl_login_manager\*.py`（Python 3.12.?? 构建的 PyInstaller 桌面程序）。
- 校验结果（`tools/pye_analyze.py`，逐文件独立子进程执行，避免多文件同进程解析时解释器崩溃）：
  - 10/10：magic 正确、`marshal.loads` 成功、所有嵌套 code object 遍历完成、`co_code` 长度为偶数、`co_lines()` 边界检查 0 异常、marshal 往返（`loads(dumps(code))`）成功、伪源码 `ast.parse` 通过。
  - 3.13 自带 `dis` 的 opcode 编号与 3.12 不同（3.13 中 `0x97/0x64/0x5a` 已不是 RESUME/LOAD_CONST/STORE_NAME），直接 `dis.dis` 会把 3.12 字节码读成乱码，因此未用 3.13 dis 反汇编；本机无 3.12 解释器/xdis/pycdc 等反编译器（`tools/` 下亦无）。
- **解码产物说明（重要）**：`pye_decoded/<name>.py` 为**结构重建源码**（不是逐句反编译源码）：包含模块 docstring、每个函数/类的签名字符串、docstring、字符串常量（含元组/字典内嵌套字符串）、引用的 `co_names`、`co_varnames`、行号，并以 `pass`/占位保证语法有效。它足以还原功能、流程、参数与版本差异，但不含原始控制流语句；**未执行任何解码代码**。若需逐句源码，需引入 Python 3.12 专用反编译器或 3.12 `dis` 环境。
- 密钥本身未出现在 `.pye` 文件头中（文件头是密文），应由加载端（打包器/loader）持有；`open_verify/vendor_files/pye_meta.json` 记录了格式与 KEY 供复现分析。

### 5.2 三个模块的整体架构与依赖

| 模块 | 源码路径（co_filename） | 技术栈 | 作用 |
|---|---|---|---|
| `login_manager.py` | `D:\ADL\adl_login_manager\login_manager.py` | Python 3.12 + **PySide6 (QtWidgets/QtCore/QtGui)** + `requests` + `playwright.sync_api`（代理测试）+ 标准库（threading/json/hashlib/ctypes/winreg/subprocess） | 上号器主程序：授权、账号/分组/代理池/平台/链接类型、并发抓包编排、协议登录、链接生成/结果表/导出、同步器入口、崩溃日志；内嵌 15+ 补丁模块 |
| `capture_worker.py` | `D:\ADL\adl_login_manager\capture_worker.py` | Python 3.12 + **Playwright (Chromium/自带 Chrome)** + `urllib.parse` + `json/re` | 浏览器抓包登录：逐平台自动填写/登录/选小号/监听请求响应提取 `token/time/sign`；小叮当缓存；自带/系统 Chrome 探测；单文件 patch `_cwsel` |
| `sync_panel.py` | `D:\ADL\adl_login_manager\sync_panel.py` | Python 3.12 + **PySide6** + `ctypes` Win32 钩子（`WH_MOUSE_LL/WH_KEYBOARD_LL`、`PostMessageW`、`GetWindowRect` 等） + `websocket`（CDP 客户端）+ `requests` + `PySide6.QSettings` | 同步器面板：CDP/PostMessage 键鼠同步、滚轮混合派发、剪贴板同步、主控徽标、ESC 急停；多开启动器（X5Game/game_launcher/Edge/Chrome）；账号/分组树与链接导入 |

**是否引用 Godot / Flutter / Electron / Unity / Cocos 等应用？**
- 全部 10 个 `.pye` 的常量、名称、docstring 中**没有** Godot、Flutter、Electron、Unity、Cocos、Laya 等字样（已全量检索 `pye_decoded/meta`、`pye_decoded/strings`）。
- 实际形态：
  - 上号器/同步器是**原生 Python + PySide6 桌面程序**，通过 `X5Game.exe`（官方斗罗大陆H5启动器，默认约 1GB/窗口）、`game_launcher.exe`（pywebview/WebView2，约 60–100MB/窗口）或 Edge/Chrome `--app`（约 200–300MB/窗口）打开 H5 游戏窗口；
  - 抓包是 Playwright 驱动 Chromium/Chrome（`launch_persistent_context`，`--app=about:blank`、`--disable-blink-features=AutomationControlled` 等）；
  - 同步器通过 Chrome DevTools Protocol（`--remote-debugging-port`，websocket）向各窗口注入 `Input.dispatchMouseEvent` / `Input.dispatchKeyEvent` / JS 滚轮事件，降级 PostMessage；
  - 与「小璃日常」的关系只在授权/机器码（`douluo_daily` 同款 `_hardware_device_id`）与业务配合（上号器生成链接给日常）上，日常自身不在这些 pye 内；python 构建环境是 PyInstaller + CPython 3.12（`base_library.zip` 为证）。

### 5.3 `login_manager.py` 主流程与编排

1. **启动/崩溃日志**：`_resolve_crash_log_path()` 优先 exe 同目录 `crash.log`，不可写回退系统临时目录；`_append_crash_log()` 常驻句柄写入；`_install_crash_handlers()` 安装 `faulthandler` + `sys.excepthook`（与 `crash.log` 中会话头格式呼应）。
2. **授权/启动**：`main()` → `QApplication` → 设置 `SOFT_QSS`/字体（Microsoft YaHei UI）→ `StartupLoginDialog`（自动读取 `load_auth_cache` 记住的账号/密码/到期时间自动登录；否则验证账号；支持 `sync_only`）+ 授权模块；
   - 旧版：补丁 `ADL 授权模块`（`%APPDATA%\ADLData` 等、`ADLData`/`adl_auth.log`、`lic.dat`）；
   - 最新版：补丁替换 `co_consts[358]` 为 **授权模块 v3**（与「小璃日常」同一授权体系：`%PROGRAMDATA%\XLCore\v3\lic.core`、43/44 字符授权码格式、机器码 `sha256` 双重加盐前 20 位、`XC3|` 签名；日常已激活则上号器直接放行；日常过期则拒绝启动，运行中过期提示并禁用；在上号器输入 v3 授权码写入同一文件，日常同步激活）。**仅记录存在与边界，不复刻/不绕过授权，不记录 HMAC 密钥等细节。**
   - `main()` 还支持 `sync_only` 直接以 `SyncPanel` 启动；主窗口初始化失败/事件循环异常均记录 `crash.log` 并弹错误框。
3. **数据与账号模型**：
   - 数据文件 `accounts_data.json` 位于 `APP_DIR`（`_find_existing_data_files`/`_migrate_data_files` 负责从旧位置迁移）；账号密码/链接字段用机器码派生密钥的 `_simple_cipher`（XOR+base64 本地模糊存储，非强加密）加密；`_dec_account_field` 兼容旧密钥迁移（`_old_cipher_key`/`_v22_machine_code`/`_legacy_mac_machine_code`），`reencrypt_accounts_if_needed` 自动重加密。
   - `Account`/`Group`/`AccountStore`：按平台维护 `platform_groups`、`current_platform`、`groups`、`allowed_servers` 白名单；`_rb_switch_platform`/`_rb_load`/`_rb_serialize` 补丁实现切换平台时认领/新建分组与平台池迁移（首次迁移现有分组归入当前平台）。
   - 分组/账号树支持：新建/重命名/删除分组、添加账号行、双击新增、TXT 导入（`账号,密码,备注`）、备注/小号名列/小号ID列、密码列代理显示、全选/反选、区服白名单校验、账号状态（⟳ 进行中/✓ 已生成/✗ 失败）。
4. **平台与链接类型**：
   - `PLATFORMS`：baseline 约 44 平台（4399、七里、凤凰QQ、猪猪游、熊猫、小叮当、E兔玩、欢乐游、真好玩、畅玩、造梦、苹果海神、尊享服、桃花里、KK玩、旋风玩、醉心、28、手游派、饺子、好游戏、会游等），后续补丁不断追加协议版并排序（见 §5.4）；平台项字段含 `login_url`、`gid`、`pid`，部分含 `proto`/`qc_game_id`/`needs_small_account`/`needs_username` 标记。
   - `LINK_TYPES`：7 种（`type1` app.xxh5.z7xz.com、`type2` 7tu7tu.com/dldl 默认、`type3` dldl.50pk.com、`type4` yihao8888.com、`type5` 新玩加速器、`type6` 猪猪游加速器、`type7` 小童话加速器），每项含 `label`/`host`/`with_empty_imei`；与说明书 7 种完全对应。
   - `LinkBuilder.build(token_data, link_type, gid, pid)`：解析 token JSON 的 `token/time/sign`，按链接类型 host 拼接直链（字符串可见 `?`/`&`、`time=`、`sign=`、`gid=`、`pid=`、`token=***`；对 4399/37 体系附 `appVer=`、`platCode=37wan`、`IMEI=`、`isPcLauncher=true` 等；部分类型 `with_empty_imei`；`quote(..., safe='')` 处理；`_v21_build`/`_hy_build` 补丁对 hao28/huiyou 直接用协议返回的 `link` 或 37/z7xz 入口）。`_v23/_v24` 补丁在拼接前把 gid/pid 校正为平台配置值（仅协议版 37 链接，防止用户手填 gid 干扰）。
5. **抓包编排（`MainWindow._start_capture` → `CaptureBatchThread._worker`）**：
   - 校验：至少勾选一个填写账号密码的账号；gid/pid 必须数字且非空（若平台配置有则自动带出）；平台必须在 `allowed_servers` 白名单（自动切换到允许平台或提示区服受限）；KK玩平台每账号必须填小号ID。
   - 构造 jobs：每条账号携带 `id/account/password/remark/link_type/use_proxy/proxy/...`，按平台规则带上 `small_account`（备注/小号名）、`small_account_id`、`small_name`、`username`（旋风玩/醉心等备注当游戏用户名）、`profile_dir`（`PROFILE_ROOT + safe_name + small_account + remark` 派生；`_cwprof` 补丁对重复 profile_dir 依次 `_u2/_u3` 去重，保证每任务独立缓存目录）、`qc_game_id`、`gid/pid`、`login_url`、`proxy_username/proxy_password`。
   - 并发：`CaptureBatchThread(max_workers=concurrent_spin.value())`；代理：手动代理池按序取用，可「用后删除」；API 自动提取（快代理/青果等，`_ProxyFetchThread` 提取、`_ProxyTestThread` 用 Playwright 真实浏览器测首代理、`_IpQuotaThread` 查询 IP 额度、`_WhitelistThread` 添加白名单）；不配代理则直连。
   - `_worker()` 按平台分流：
     - 先查 `PLATFORMS[platform].get('proto')` 或平台短名/特定平台名：`4399`/`7li`/`xms`/`zzy` 走 `proto_4399_token`/`proto_7li_token`/`proto_xms_token`/`proto_zzy_token`（`_proto_lock`/`_proto_throttle` 串行限速）；失败时按平台策略回退浏览器抓包（文案「协议登录失败，回退浏览器抓包」）或纯协议不回退（「协议登录失败（纯协议模式，不回退浏览器）」，说明书：协议版失败不回退浏览器，4399 除外）。
     - 补丁追加的协议版：`qitu`（七兔）、`zzygold`（猪猪游-黄金极速服-协议版）、`xfgold`（旋风玩-黄金极速服-协议版）、`cwjisu`（畅玩-青春极速服-协议版）、`hao28`（28-昊天服-协议版）、`7lits`（七里-天使极速服-协议版）、`huiyou`（会游-黄金极速服-协议版）分别包装 `_worker` 分流到对应 `proto_*_token`。
     - 浏览器抓包按平台选择 `run_capture_xiaodingd/etuw/panda/zuixin/28zhe/7li/zhenhaowan/changwan/zaomeng/kkw/baihu/xuanfeng/haishen/qq/syyp/huanleyou/jiaozi/ggxx/run_capture(4399)`；`_ensure_capture_worker()` 懒加载 `capture_worker` 模块（首次缓存）。
   - 每个 job 结果通过 Qt 信号 `one_done(account_id, account_display, token_json, proxy_used, error)` → `_on_one_done`：解析 token JSON → `LinkBuilder.build` 生成链接 → 记录 `link/link_type/generated_at/expires_at` 到账号并 `store.save()` → 刷新结果表（序号/账号/生成时间/到期时间/直连链接/操作[复制/打开]）。
   - `_export_links`：导出当前分组全部链接到导出目录 `链接_时间戳.txt`；`_clear_links` 清空已生成链接；`_clear_xiaodingd_cache` 清除小叮当 cookies/localStorage 缓存。
6. **同步器入口**：`_open_sync_panel` 动态加载同目录 `sync_panel.SyncPanel(store=...)`，传入主程序 `AccountStore`（共享账号/分组/链接），失败弹「同步器加载失败/启动失败」；`main()` 在 `sync_only` 模式直接启动 `SyncPanel`。
7. **说明**：`login_manager` 本身**不打开游戏窗口、不执行日常任务**；其"任务编排"本质是抓包登录任务队列（多账号、并发、代理、协议/浏览器分流、重试/停止）。

### 5.4 `login_manager.py` 内嵌补丁模块（`exec(code_object, globals())` 注入）

**注入机制（由补丁 docstring 原文证实）**：
- `co_consts[358]`（授权模块）docstring："注入方式：替换 `login_manager.pye` 模块顶层 `co_consts[358]` 的 code object。模块字节码执行 `exec(代码对象, globals())` 时自动安装。"
- 补丁代码说明由 `patch_v6.py` 将源码 compile 后指令级注入 pyc 模块尾部（`__name__` 判断块之前），模块加载时 `exec` 执行 `globals()` 安装猴子补丁。

| co_consts 索引（最新版） | 模块/补丁 | 作用（来自 docstring/常量/函数名） | 日志文件（`%APPDATA%\ADLData`） |
|---:|---|---|---|
| 358 | 授权模块 v3（`_xl3_*` / `_Xl3ActivationDialog`） | 替换旧 ADL；与日常共用 v3 授权、`%PROGRAMDATA%\XLCore\v3\lic.core`、授权窗替换、隐藏顶栏旧标签、主窗剩余时间标签（60s 复查） | `adl_auth.log` |
| 359 | 七兔-黄金极速服（v16 后改名「-协议版」） | `PLATFORMS` 注册、`proto_qitu_token`、`CaptureBatchThread.run/_worker` 分流、平台分组 `_rb_*` 迁移/切换、账号树小号列/占位转换、白名单补入、启动抓包包装 | `rollback.log` |
| 360 | `cwsl`（畅玩小号登记） | 包装 `_next_job`，从账号行推算小号序号+名称（`small_account_id`/`small_account`/`remark`/`small_name`）并登记线程属性 `_cwsel_small` | `cwsel.log` |
| 361 | `cwprof`（每任务独立缓存目录） | 包装 `CaptureBatchThread.__init__`，对重复 `profile_dir` 去重为 `_u2/_u3...` | `cwsel.log` |
| 362 | v14 | 新增「猪猪游-黄金极速服-协议版」「旋风玩-黄金极速服-协议版」；`proto_zzy_gold_token`、`proto_xf_gold_token`；37 JWT→token/time/sign（`_v14_finish`）、RSA/AES 签名辅助；`_worker` 分流包装 | `proto_v14.log` |
| 363 | v16 | `PLATFORMS` 重排：非协议版在前、协议版按名置底 | `proto_v14.log` |
| 364 | v17 | 新增「畅玩-青春极速服-协议版」，`proto_cwjisu_token`（支持小号序号，`/h5/login/dologin`），`_worker` 分流 | `proto_v14.log` |
| 365 | v18 | 中文按拼音排序（平台名→拼音键），普通平台保持原相对顺序、协议版按拼音置底 | `proto_v14.log` |
| 366 | v19 | 包装旋风玩黄金极速协议：若原逻辑拿到的是短 u_token（匿名 JWT），改用完整 token | `proto_v14.log` |
| 367 | v20 | 协议版小号序号列可编辑（旋风玩等）；`_V20_SMALL_PROTOS`；小号列刷新/占位转换包装 | `proto_v14.log` |
| 368 | v21 | 新增「28-昊天服-协议版」；`proto_28hao_token`（28折登录→小号列表→小号进入→600uu init/login→ggxx→37 入口 URL）；`LinkBuilder.build` 用 37 入口；小号序号扩展到 hao28 | `proto_v14.log` |
| 369 | v23 | `_on_one_done` 前把 gid/pid 校正为平台配置（协议版 37 链接生效）；`showEvent` 首屏校正；`_on_platform_changed` 包装 | `proto_v14.log` |
| 370 | v24 | 固定 gid 协议版集合 `_V24_FIXED_GID_PROTOS`：拼接前/切平台时统一校正 gid/pid | `proto_v14.log` |
| 371 | v25 | 新增「28-黄金魂环服」（后被 v27 删除）；`_is_zhe28_platform` 扩展、账号分组指向 `zhe28_groups` | `proto_v14.log` |
| 372 | v26 | 新增「七里-天使极速服-协议版」；自实现 AES-128-CBC/ZeroPadding + RSA 签名；`proto_7li_ts_token`；`_worker` 分流 | `proto_v14.log` |
| 373 | v27 | 删除「28-黄金魂环服」、新增「28-黄金老板服」；zhe28 分组包装 | `proto_v14.log` |
| 374 | v28 | 平台列表最终排序（`_V28_PY` 拼音表、`_V28_BROWSER_LAST`；`_v18_key`/`_v28_key`、lambda/genexpr） | `proto_v14.log` |
| 375 | 会游（`_hy_*`） | 新增「会游-黄金极速服-协议版」；`proto_huiyou_token`（`/h5/login`、`qili-udid-`、37 sign/qc_sign）；`_hy_load` 补白名单；`_hy_worker` 分流；`_hy_build` 链接（37 / xxh5 z7xz） | `[huiyou]` 前缀日志（未写文件） |

> 协议登录函数（root 与补丁合计）：`proto_4399_token`、`proto_7li_token`、`proto_xms_token`、`proto_zzy_token`、`proto_qitu_token`、`proto_zzy_gold_token`、`proto_xf_gold_token`、`proto_cwjisu_token`、`proto_28hao_token`、`proto_7li_ts_token`、`proto_huiyou_token`。均基于 `requests` + 平台自定义 AES/RSA/签名/MD5 流程，返回 `{token,time,sign}` 或 `{link,...}`；分析中不记录其密钥/盐常量。

### 5.5 `capture_worker.py` 流程

- **模块 docstring**：自包含抓包登录模块；默认 4399 OAuth 登录页（`ptlogin.4399.com/oauth2/authorize.do`，Playwright 自动填写授权），监听网络请求/响应提取 `token/time/sign` 给主程序生成直链；Python 3.12 + Playwright；不依赖项目其他文件。
- **浏览器/环境准备**：
  - `_find_ms_playwright()`：复用项目内已有 `ms-playwright/chromium-*`（检查 `PLAYWRIGHT_BROWSERS_PATH`、`sys.frozen/_MEIPASS`、`_internal`、`USERPROFILE/AppData/Local/ms-playwright`、`C:\ms-playwright` 等），避免重复下载；
  - `_find_bundled_chrome()`：程序目录 `Chrome/chrome.exe`、`Chrome/chrome-win/chrome.exe`（含大小写）；`_find_system_chrome()`：仅 Chrome（注册表 App Paths + 常见路径，不使用 Edge）；
  - `_patched_pwcm_init()`：包装 `PlaywrightContextManager.__init__`，设置 `PLAYWRIGHT_BROWSERS_PATH`；
  - `_parse_proxy()`：支持 `host:port`、`user:pass@host:port`、`http(s)://`、`socks5://`；行内认证优先于全局 `proxy_username/proxy_password`；错误抛「代理格式错误」。
- **通用 `_Capture` 抓包器**（gid, pid, prefer_base64）：
  - `on_request`：检查请求 URL 是否含直连链接特征（`DIRECT_LINK_RE`：`7tu7tu.com/dldl`、`dldl.50pk.com/login.php`、`app.xxh5.z7xz.com/login.php`、`yihao8888.com/login.php` 等），命中则 `_extract_token_from_direct_link` 解析 `token/time/sign`；`prefer_base64` 模式下拒绝非 BASE64 token；
  - `on_response`：从响应 URL、headers、响应体（仅 content-type 为 json/javascript/text/html/xml/plain，且 URL 含 login/auth/sign/game/user/api/50pk.com/7li.cn/7tu7tu/zxwyouxi/dldl/time 等）→ `_parse_json_or_jsonp` → `_find_token_data` 递归找含 `{token,time,sign}`（可含 `state/data`）的子字典；非 BASE64 token 先记为 `_candidate_token`；
  - `use_candidate()`：超时未拿到 BASE64 token 时用候选兜底；**`prefer_base64=True` 时禁用兜底**（注释：非 BASE64 的 MD5 token 生成链接本身是坏的，宁可失败）；
  - `_try_extract_from_page()`：在主页及所有 frame 执行 JS 读取 `window.gameInfo.token/time/sign` 等页面内变量，也可直接回填 capture。
- **通用 `run_capture` 流程**：校验 Playwright → 解析代理/设置 `user_data_dir=profile_dir` → `chromium.launch_persistent_context`（窗口尺寸、移动端 UA、`--no-sandbox`、`--disable-blink-features=AutomationControlled`、`--window-size`、`--app=about:blank`、忽略 https 错误等；优先自带/系统 Chrome 可执行文件）→ 挂 `on_request/on_response` → `goto(login_url)` → 检测是否登录页/错误提示 → 循环填写提交（最多重试）→ 处理「授权并登录/授权登录/同意授权/确认授权/允许授权/继续登录/继续/进入游戏/开始游戏」→ 检测验证码（提示手动完成并等待）→ 轮询 `token_data` + `_try_extract_from_page` 直到超时/stop_event → 返回 token dict 或 None。
- **平台专用浏览器流**（20+ 个 runner，签名统一含 account/password/proxy/login_url/gid/pid/log/stop_event/profile_dir/timeout_ms/window_width/window_height/proxy_username/proxy_password，部分追加 small_account/small_account_id/skip_small_account/small_name/username）：
  - `run_capture`（4399）、`run_capture_7li`（d.7li.cn；实际委托 `_run_capture_7li_orig`，顶部包装：若 `login_url` 含 `huiyouyx` 则转 `run_capture_huiyou`）、`run_capture_huiyou`（会游 `#/play→#/login`、telRule/passwordRule、37wan token 嗅探）、`run_capture_qq`（ptlogin2.qq.com；清空/强制写入/点击登录/Touch/Mouse/pt.submitEvent 兜底、防水墙验证码识别与等待用户手动完成）、`run_capture_panda`（熊猫 xmshouyou；协议 radio 真点击、iframe 内小号「进入游戏」按钮按行去重映射、按小号名/ID选）、`run_capture_zhenhaowan`（真好玩 tian-xsy）、`run_capture_changwan`（畅玩 h5.xingyuyx：协议必勾选；`_cwsel_install` 补丁包装 `_cw_try_enter_game` 与 `run_capture_changwan`，通过 `_cwsel_collect_rows` 收集「小号①_1 + 进入游戏」行、`_cwsel_pick_row` 选择、`_cwsel_click_row` JS 点击+Playwright 兜底）、`run_capture_zaomeng`（造梦）、`run_capture_haishen`（37 手游 iframe 登录）、`run_capture_baihu`（KK玩白虎 UNI-APP/shadow DOM 登录、选区进入）、`run_capture_xuanfeng`（旋风玩：切「帐号登录」、填账密、按 `username` 选游戏用户名小号）、`run_capture_xiaodingd`（小叮当：立即开玩→SDK 登录→React setter 填值→直接提交/iframe 查找→小号名/序号滚动定位→进入游戏；含 `_xldd_*` 缓存保存/应用 cookies+localStorage+sessionStorage，按 `game_id` 存 `xiaodingd_cache/*.json`）、`run_capture_zuixin`（醉心 zx300，小号名选择）、`run_capture_28zhe`（28 折：React 填值、协议勾选、page/frame 扫描进入游戏、`small_account_id`/`username`）、`run_capture_etuw`（E兔玩）、`run_capture_syyp`（手游派 zjdzb，去玩→登录→小号选择）、`run_capture_kkw`（KK玩：`_KKWParamSniffer` 嗅探请求参数；uni-app/Vue 填表；协议三种方案；`small_account_id` 必填；选服/白虎/昊天）、`run_capture_huanleyou`（欢乐游）、`run_capture_jiaozi`（饺子 jzsyvip u-checkbox、小号 iframe box/play）、`run_capture_ggxx`（好游戏 ggxx.net：密码登录 tab、iframe 登录、小号卡片选择/滚动）。
- **小号选择实现差异（重要）**：
  - `_cwsel_pick_row(rows, want, want_name)`（畅玩）docstring 明示优先级：**明确序号 > 纯数字名称当序号 > 名称精确匹配 > 名称包含匹配 > 第 1 行**（代码参数 `want` 先于 `want_name`）；与说明书"名称优先于序号"不一致。
  - 熊猫/小叮当/28/旋风/醉心/好游戏/饺子/手游派等各有 `small_account`/`small_account_id`/`small_name`/`username` 参数，`login_manager._worker` 按平台传参并带 `skip_small_account`。
- **补丁模块**：`co_consts[226]` 为嵌套 `<module>` `_cwsel_*`（安装到 `run_capture_changwan`/`_cw_try_enter_game`，写 `%APPDATA%\ADLData\cwsel.log`），对应说明书 v7「畅玩支持指定小号」。
- **与上号器主程序契约**：返回 `dict` 含 `token/time/sign`（或协议版含 `link`）；失败返回 `None` 并写日志；`login_manager` 通过 `run_capture*` 名称调用，`capture_worker.pye` 的 `customer_pre_update` 快照与当前完全一致，说明该模块未随 10-21 更新变化。

### 5.6 `sync_panel.py` 流程

- **模块 docstring**："同步器面板 —— 小璃上号器集成模块；从斗罗大陆H5挂机_CDP版.py 提取核心同步逻辑，用 PySide6 重写 UI；风格与小璃上号器一致（SOFT_QSS 卡片式布局）"。可选从 `login_manager` 导入 `Account/Group/AccountStore`（不可用时 `SimpleNamespace` 兜底）。
- **窗口工具**：`find_hwnd_by_pid`/`find_hwnd_by_title`/`find_render_widget_canvas`（递归找 `Chrome_RenderWidgetHostHWND`，兼容 WebView2 多级子窗）、`move_resize_window`、`flash_window`、`bring_window_to_front`、`get_screen_size`；`MasterOverlayBadge` 在主控窗口上方显示「★ 主控 · 操作此窗口 ★」并跟随移动。
- **`CdpInputClient`**：为每个 Chrome/WebView2 窗口的 DevTools 端口建 websocket；`_connect_fresh`/`_recv_loop`/`_safe_reconnect`/`_query_dpi`（DPI 缩放换算 CSS 坐标）/`_send_and_wait`（响应池避免与 recv 冲突）；方法：`mouse_move/mouse_down/mouse_up/wheel`（多策略滚轮，WebView2 兼容：CDP `Input.dispatchMouseEvent` + JS 派发诊断 + PostMessage）/`key`/`focus_game_input`/`insert_text`（`Input.dispatchKeyEvent` char）。
- **`WindowSynchronizer`**：`start(master_hwnd, slave_hwnds, mode, ...)`：
  - 校验主控/至少 1 个跟随窗口；记录主控/从窗口 Canvas HWND 与矩形；优先使用已预连接的 CDP clients（`pid_to_port`），否则并行 `_scan_cdp_port_for_hwnd`（netstat/端口探测 `X5Game`/Chrome 进程）连接；对每个从窗口用 CDP `Runtime.evaluate` 测 JS 连通（读 `document.title`/UA）；若 CDP 全失败则 `mode='canvas_postmessage'` 回退；
  - 启动 `_dispatch_thread/_dispatch_loop`、`_health_thread/_health_loop`（健康检查/断线异步重连）、`_hook_runner`（WH_MOUSE_LL/WH_KEYBOARD_LL 钩子线程）、剪贴板监控 `_start_clipboard_monitor`、主控徽标；
  - 鼠标：`_on_mouse_event` 用低级鼠标钩子抓取，过滤 `LLMHF_INJECTED`（防自身注入回环）；焦点检查（`GetForegroundWindow` 为 master 或 master 子窗口/根窗口；`_is_master_active` 10ms 缓存；非主控活动时过滤），坐标映射到各从窗口 canvas（`_compute_slave_positions` 按从窗口 canvas 尺寸/偏移换算）；`WM_MOUSEWHEEL` 用 `_parse_wheel_delta` + `_dispatch_wheel_hybrid`（CDP + JS + PostMessage 三路并行）；`_dispatch_mouse` 在 `cdp` 模式提交线程池 `_cdp_one_client`，否则 `_dispatch_via_postmessage`（`canvas_postmessage` 模式）；
  - 键盘：`_on_keyboard_event` 过滤 `LLKHF_INJECTED`，维护 Shift/Ctrl/Alt 状态、IME 组合状态；`VK_ESCAPE` → 触发停止；`_dispatch_kbd` 在 `cdp` 模式 `_cdp_one_keyboard`，否则 `PostMessageW` 到从窗口；Ctrl+C/V 触发剪贴板同步；
  - 剪贴板：`_clipboard_monitor_loop` 轮询系统剪贴板（hash 去重）；`_sync_clipboard_to_slaves` → 各 CDP client `_cdp_clipboard_sync`；
  - `stop()`：停止标志、关闭线程池、`PostThreadMessageW(_hook_tid, ...)`、`UnhookWindowsHookEx`、停止剪贴板线程、销毁徽标、关闭 CDP clients。
- **`MultiGameManager`（多开启动器）**：
  - 模式 `x5game`：默认查找 `X5Game.exe`（`D:\Program Files\斗罗大陆H5\X5Game.exe`、`C:\Program Files\斗罗大陆H5\X5Game.exe`、`X5Game.exe` 等）；`batch_start(urls, win_w, win_h, gap, no_rename, acc_names)`：按屏幕分辨率计算可容纳列×行，内存预警，阶段 1 `Popen` 启动所有游戏进程（参数含 `--remote-debugging-port=`、`--window-size=`、`--window-position=`、`--no-sandbox`、`--remote-allow-origins=*`、`--mute-audio`、`--disable-back-forward-cache`、`--aggressive-cache-discard`、`--disable-features=MediaRouter,CalculateNativeWinOcclusion`、`--disable-accelerated-video-decode` 等）；阶段 2 并行 CDP 导航/定位窗口、记录 pid/port/hwnd/cdp_ok/acc_name 等；`stop_all` 结束进程。
  - 轻量模式 `lightweight`：`_find_launcher_exe`（`game_launcher.exe`，空则自动查找）→ `_batch_start_pywebview`（pywebview/WebView2，约 60–100MB/窗）→ 降级 `_batch_start_pywebview_standalone`（独立进程模式，~80–120MB/窗）→ 再降级 `_batch_start_edge_app`（Edge/Chrome `--app`，~200–300MB/窗）。
- **`SyncPanel` UI**：卡片式布局（路径卡片：X5Game 路径/启动器路径/轻量模式勾选/窗口宽高/间距/自动查找；账号管理卡片：分组下拉+新建/重命名/删除、账号树（ColoredTreeWidget 多列带颜色）、添加账号/删除/导入链接（`_ImportLinksDialog` 粘贴链接，无需抓包）、全选；账号卡片：勾选账号与链接、启动/停止游戏；同步卡片：刷新窗口列表（轮询 CDP 端口与窗口）、主控下拉、窗口中转勾选表、开始/停止同步；日志卡片可折叠）；使用 `QSettings` 持久化设置；日志通过 Qt Signal 跨线程更新；导入/账号数据写回 `login_manager` 共享 `store`（`accounts_data.json`）。
- **与说明书一致性**：说明书同步器说"后台注入、不抢焦点、仅主控前台同步、主控关闭自动停止、ESC 急停"在代码中均有对应（CDP 后台注入、前台检查、`IsWindow` 检查/健康循环、`VK_ESCAPE` stop）。

### 5.7 版本差异（virgin / customer_pre_update / pre_v14…pre_v18）

**关键结论**：
- `capture_worker.pye` 与 `capture_worker_customer_pre_update_20261021_1536.pye` **字节完全相同**（SHA-256 均 `3670fa79288d9edb14b4e6c2f78b06a24a17503edef72df1a272c28debc1f81e`），无需区分两版。
- `sync_panel.pye` 仅一个版本（无历史快照）。
- `login_manager` 版本链（按文件时间/内容演进）：`customer_pre_update 10-21 15:36` → `pre_v14 10-22 23:08` → `pre_v15 10-22 23:11` → `pre_v16 10-22 23:15` → `pre_v17 10-23 03:16` → `pre_v18 10-23 03:36` → `login_manager.pye`（最新，含 v14–v28 全部 + 会游 + v3 授权）。

| 对比 | 新增 | 删除 | 变更 | 说明 |
|---|---:|---:|---:|---|
| `customer_pre_update` → `pre_v14` | 0 | 0 | 4 | 仅 ADL 授权模块：`_adl_log`/`_adl_hw_id` 微调 + 嵌套模块 `#1`（ADL）doc 变化；`<module>#0` 字节码同长微调（无字符串/常量变化） |
| `pre_v14` → `pre_v15` | 23 | 0 | 1 | **加入 v14 补丁**：`<module>#5` 及 `_v14_log/_v14_pubkey/_v14_eu/_v14_rsasign/_v14_sign37/_v14_ext/_v14_finish/proto_zzy_gold_token/proto_xf_gold_token/_v14_worker`；根模块长度 3558→3588（追加 exec 链） |
| `pre_v15` → `pre_v16` | 0 | 0 | 2 | 嵌套模块 `#2`（七兔）doc 由「七兔-黄金极速服」→「七兔-黄金极速服-协议版」；根模块 co_code 微调（同长） |
| `pre_v16` → `pre_v17` | 5 | 0 | 1 | **加入 v16 补丁**：`<module>#6`、`_v16_log/_v16_reorder`（普通在前、协议版按名置底）；根模块 3588→3618 |
| `pre_v17` → `pre_v18` | 10 | 0 | 1 | **加入 v17 补丁**：`<module>#7`、`_v17_log/_v17_ext/proto_cwjisu_token/_v17_worker/_v17_reorder`（畅玩-青春极速服-协议版）；根模块 3618→3648 |
| `pre_v18` → `login_manager`（最新） | 109 | 23 | 3 | 删除 ADL 授权 21 个函数 + 2 个模块函数（`_adl_*`、`_AdlActivationDialog`）→ 替换为 23 个 `_xl3_*`/`_Xl3ActivationDialog`（v3 授权）；新增 `<module>#8–#18`：v18（拼音排序）、v19（旋风玩完整 u_token）、v20（协议版小号序号列）、v21（28-昊天服-协议版）、v23/v24（协议版 gid/pid 校正）、v25（28-黄金魂环服 + zhe28 分组）、v26（七里-天使极速服-协议版）、v27（删 28-黄金魂环服/增 28-黄金老板服）、v28（最终拼音排序）、hy（会游-黄金极速服-协议版）；根模块 3648→3978；七兔模块 `#7`（复刻序号）字节码微调 |

> 完整机器可读 diff（含每个变更函数的行号、代码长度、字符串增删、名称增删；敏感常量已脱敏）：`pye_meta_diff.json`。

### 5.8 关键结构/代码摘录（脱敏，总计 ≤200 行）

```text
# [1] PYE1 头部结构（捕获文件前 40 字节，hex）
PYE1 | b93ca719 e2774b91 0dc366f0 288b53b4 | 5a3ca719 e384359a 0dc3f1f0 4c8e09b4 ...
# 解密（从 offset 4 起，16 字节循环 XOR KEY=5a3ca719e2774b910dc366f0288e53b4）：
e3 00000000 00000000 00000000 05000000 00000100 f3 7e0b0000 9700 6400 5a00 ...
^TYPE_CODE ^argcount ^posonly  ^kwonly    ^stacksize ^flags   ^co_code(str,len=2942) ^RESUME ^LOAD_CONST 0 ^STORE_NAME 0
```

```text
# [2] login_manager 授权模块 v3 注入说明（docstring 摘录，敏感常量省略）
"斗罗大陆H5上号器 · 授权模块 v3（与「小璃日常」同一授权体系）
 注入方式：替换 login_manager.pye 模块顶层 co_consts[358] 的 code object。
 模块字节码执行 `exec(代码对象, globals())` 时自动安装。
 与旧 ADL 版的区别：
   1. 授权码 / 机器码 / HMAC 密钥 / 存储文件 全部改用「小璃日常」v3 那一套：%PROGRAMDATA%\XLCore\v3\lic.core
   2. 日常已激活 -> 上号器直接放行，不弹授权窗
   3. 日常已过期 -> 上号器同样拒绝启动；运行中过期会提示并禁用主窗
   4. 在上号器里输入 v3 授权码，写入同一文件，日常也同步激活"

# [3] CaptureBatchThread._worker 分流（名称/字符串摘录）
proto 平台短名: 4399 / 7li / xms / zzy ; 平台标记: qitu / zzygold / xfgold / cwjisu / hao28 / 7lits / huiyou
失败文案: "：协议登录失败，回退浏览器抓包" | " 协议登录失败（纯协议模式，不回退浏览器）"
浏览器 runner: run_capture / run_capture_xiaodingd / etuw / panda / zuixin / 28zhe / 7li / zhenhaowan /
               changwan / zaomeng / kkw / baihu / xuanfeng / haishen / qq / syyp / huanleyou / jiaozi / ggxx
小号参数: small_account / small_account_id / small_name / skip_small_account / username

# [4] capture_worker _Capture（签名/字符串摘录）
class _Capture(gid, pid, prefer_base64):
    def reset(): "清空已抓到的 token 状态，便于在关键步骤（如点击小号）后重新抓取最新 token。"
    def on_request(req): url -> _find_direct_url_in_text -> _extract_token_from_direct_link ; prefer_base64 校验
    def on_response(resp): url/headers/body(json/js/html/xml/plain) -> _parse_json_or_jsonp -> _find_token_data
                           token_data 键集合 {token,time,sign}（可含 state/data）
    def use_candidate(): docstring "超时仍未拿到BASE64 token时，使用候选token兜底。注意：prefer_base64=True
                          模式下禁用兜底，因为非BASE64的MD5 token生成的链接本身就是坏的…"
DIRECT_LINK_RE 覆盖: 7tu7tu.com/dldl | dldl.50pk.com/login.php | app.xxh5.z7xz.com/login.php | yihao8888.com/login.php
小叮当缓存: _xldd_save_cache/_xldd_apply_cache -> xiaodingd_cache/<game_id>.json
           {saved_at, game_id, cookies, local_storage, session_storage}
_chat 小号选择（畅玩 _cwsel_pick_row docstring）:
    "选第几行（0 起）。优先级：明确序号 > 纯数字名称当序号 > 名称精确匹配 > 名称包含匹配 > 第 1 行"

# [5] LinkBuilder.build（参数/字符串摘录）
LinkBuilder.build(token_data, link_type, gid, pid)
  token/time/sign + gid=/pid= + 链接类型 host（7 种；type2 默认 7tu7tu）
  4399/37 体系附加参数: appVer= / platCode=37wan / IMEI= / isPcLauncher=true / with_empty_imei
  token 经 urllib.parse.quote(..., safe='') 输出（实际链接中的 token=*** 已脱敏）

# [6] sync_panel 同步引擎（名称/字符串摘录）
WindowSynchronizer.start(master_hwnd, slave_hwnds, mode, ..., pid_to_port, slave_pids, master_pid, pre_connected_clients)
  modes: 'cdp'（默认）| 'canvas_postmessage'（CDP 全失败回退）
  钩子: WH_MOUSE_LL / WH_KEYBOARD_LL；过滤 LLMHF_INJECTED / LLKHF_INJECTED；VK_ESCAPE -> "收到 ESC，紧急停止同步"
  焦点: GetForegroundWindow/GetAncestor(GA_ROOTOWNER)/IsChild；仅主控活动时派发
  滚轮: _dispatch_wheel_hybrid（CDP + JS + PostMessage 三路）
  剪贴板: Ctrl+C/V 触发 _sync_clipboard_to_slaves -> CDP _cdp_clipboard_sync
  CDP: Runtime.evaluate 测试连通；Input.dispatchMouseEvent / Input.dispatchKeyEvent；_query_dpi 换算 CSS 坐标
MultiGameManager.batch_start(urls, win_w, win_h, gap, no_rename, acc_names):
  x5game: X5Game.exe --remote-debugging-port= / --window-size= / --window-position= ...
  lightweight: game_launcher.exe (pywebview/WebView2 60-100MB) -> standalone -> Edge/Chrome --app (200-300MB)
```

---

## 6. `base_library.zip` 检查

- 文件：`file_kt2.tmb0rjpsad-1bc26ff1/file_kt2.tmb0rjpsad_base_library.zip`，1,332,263 bytes。
- 内容：**155 个文件，全部为 `.pyc`**（无 `.py`、无数据文件、无业务模块）；解压总大小 1,314,343 bytes；zip 成员均为 STORED 存储（zip 比内容大 12,920 bytes 为 zip 结构开销）。
- 所有成员 pyc magic = **3531（0x0DCB）= CPython 3.12**（`importlib.util.MAGIC_NUMBER` 3.12 对应值），与 `.pye` 解密后 marshal 的 3.12 code-object 形态、以及 `capture_worker` docstring「运行环境：Python 3.12」一致。
- 顶层条目 29 个：`collections/`、`encodings/`、`re/` 及 `abc.pyc`、`_collections_abc.pyc`、`_weakrefset.pyc`、`codecs.pyc`、`copyreg.pyc`、`enum.pyc`、`functools.pyc`、`genericpath.pyc`、`heapq.pyc`、`io.pyc`、`keyword.pyc`、`linecache.pyc`、`locale.pyc`、`ntpath.pyc`、`operator.pyc`、`os.pyc`、`posixpath.pyc`、`reprlib.pyc`、`sre_compile.pyc`、`sre_constants.pyc`、`sre_parse.pyc`、`stat.pyc`、`traceback.pyc`、`types.pyc`、`warnings.pyc`、`weakref.pyc`。
- 结论：这是 PyInstaller 生成的**标准库引导包**（运行时依赖集合），**不含厂商业务代码/配置/凭据**；无直接可用模块，仅提供打包环境线索（CPython 3.12 + PyInstaller；上号器 exe 为 PyInstaller 打包，业务代码即被 PYE1 包裹的 `login_manager/capture_worker/sync_panel`）。未执行其中任何字节码。完整清单见 `base_library_listing.json`。

---

## 7. 对 `docs/13-全功能复刻覆盖表.md` 与 replica 代码的可执行修正建议

> 原则：只记录基于新上传文件可证实的事实与差距，不涉及授权绕过、不复制厂商密钥/协议签名实现。

### 7.1 对 docs/13 的修正

1. **任务总数与排序口径**：
   - 说明书 v2.5.4 明确为 **42 项**（含 #42 切号循环；末尾未列 autoswitch）；docs/13 §2 以 `config.json` 的 `task_checked` **43 项**（含 #43 autoswitch）为准，两者差 1 项。建议在 docs/13 标注「用户可见 42 项（v2.5.4 文档顺序）/ 配置 43 项（含隐藏 autoswitch）」，并注明 `_guard_boot.py` 的 `_XL_MOVE_AFTER_DIV_KEYS=["活跃领取","邮件领取","背包清理"]` 会把这三项重排到 `divpvp` 之后。
   - v2.5.4 文档顺序中 #34 活跃领取、#35 邮件领取、#36 背包清理、#37 神界Boss、#38 中枢拍卖、#39 神魂祈愿、#40 神魂试炼、#41 中枢送人头、#42 切号循环；与 docs/13 当前编号（34 kfboss、35 auctionbuy、36 soulpray、37 soultrial、38 divpvp、39 活跃领取、40 邮件领取、41 背包清理、42 切号循环、43 autoswitch）不同。建议同时保留两套编号映射，避免按编号对照时错位。
2. **修正 #19 魂印分解 / #20 魂环强化 / #21 魂环分解机制描述**：
   - 说明书明确这三项均为**协议模式**（不是模板/图色）：
     - #19 魂印分解：一键分解纳物袋中全部可分解魂印，**高品质魂印自动保留**（docs/13 现写 `分解→批量分解→相同魂环保留一个→确认分解`，是手动界面流程，不是原软件实现路径）。
     - #20 魂环强化：**批量强化全部已穿戴魂环至上限，升阶环自动跳过**（docs/13 现写 `魂环背包/魂环强化/强化10次`，与"至上限"不符）。
     - #21 魂环分解：一键分解背包内全部**无星**魂环，高品质自动保留（docs/13 写"同分解模板链"）。
   - 建议 docs/13 将这三项的状态改为「协议/JS 模式，当前 replica 以模板链代替（不等价，未校准）」；模板链只作降级探索且默认关闭。
3. **修正 `ring_enhance_once` / `equip_enhance_once` 语义**：
   - 说明书：「强化：可设置魂环强化、装备强化**仅执行一次**，**默认强化至上限**」→ `false` 表示"不是仅一次"=强化至上限；`true` 表示只强化一次。docs/13 §3 将 `ring_enhance_once=false` 描述为「默认关闭（false）」不准确，建议改为「false=强化至上限；true=仅一次（默认 false）」；`equip_enhance_once` 同理。
4. **修正 #22–#29 协议模式清单**：
   - 说明书对 #22 装备合成、#23 装备一键穿戴、#24 装备强化、#25 套装升级、#26 强化套装、#27 魂导器强化、#28 魂环亲和、#29 天赋学习（一键满级，5 名角色×武魂/魂环/通用三页签）、#11/#30 学院试炼、#15 杀戮之都、#16/#17 海神九考、#18 绝世唐门、#31/#32 斗罗之路、#34 活跃领取、#35 邮件领取、#36 背包清理、#37 神界Boss **全部标注为协议模式**（通过游戏底层通信/页面内协议，不依赖画面识别）。docs/13 中这些项多为「模板未校准/待实现/跳过」，建议统一增加一列「厂商实现机制=协议模式」，并说明当前 replica 仅模板探索或未实现，避免把"图色模板未校准"当成厂商方式。
   - 具体细节补充：#22 品质 3 紫/4 橙同 ID 三合一，不足 3 跳过，新服自动启用备用合成协议；#23 全部角色逐个一键穿戴、仅评分更高替换；#24 按角色顺序强化、材料耗尽停止；#27 魂导器为红尘庇护/审判之剑/瀚海乾坤；#29 5 名角色逐一枚举武魂/魂环/通用三页签。
5. **#36 背包清理 20 项清单与子选项补全**：
   - 补入说明书 20 项原文顺序（见 §2.1.3）；增加「兽魂档位（按宝箱等级选兽魂档位）」「开出物选择：魔晶/御之星尘（强化材料礼包）」两个子参数；注明其实现为协议模式、按勾选项执行、出售仅处理系统判定可售普通装备/道具（高品质保留）。
6. **#35 邮件领取 / #34 活跃领取 / #37 神界Boss 机制口径**：
   - 说明书把 #34/#35/#37 也归为协议模式；docs/13 已有模板实跑证据（活跃 30 箱、邮件 X5_Mail 全部领取），建议保留现有已验证证据并标注「厂商为协议模式；replica 的模板路径为等价界面替代，非同一实现」；#37 神界Boss 说明书提到按勾选顺序挑战、归属别人立即退出换下一只（与 `KF_CFG` 对应）。
7. **#13 世界首领数量口径冲突**：
   - 说明书「三个页签共 **19 只**世界首领」 vs docs/13 `worldboss_cfg.ids` **20 个**。建议在 docs/13 标注此差异，以实际 config/运行时树核对（可能含 1 个未分页/重复/已下线项）。
8. **#12 魂兽森林补充神境参数**：
   - 说明书参数含「挑战年份 + 神境（天使/罗刹/海神）」；docs/13 只记录 `soul_beast_years_checked` 10 档与 `soul_beast_times=12`，建议补充「神境选择」参数名待核对（`soul_beast_*` 其它字段）。
9. **#42 切号循环规则细化（修正跳过理由表述）**：
   - 说明书：每批默认 30；**按分组分批、不跨组凑数**；组内不足有几个开几个；无限循环直至手动停止；分批开窗→跑任务→自动关本批→下一批；期间勿手动操作窗口/勿睡眠；多开卡顿调小批量。
   - 该功能只依赖**上号器生成的分组直连链接**（日常本身不存账号密码），并非必须"绕过登录"；docs/13 可把跳过理由改为「多链接/多窗口生命周期，超出当前单链接自动范围」，并保留安全边界（不绕过登录/授权）。若后续实现，参数 `qiehhao_batch=30` 与不跨组规则应写入代码。
10. **窗口同步器机制修正**：
    - docs/13 现把"窗口同步/平铺"归入"依赖原 exe/Windows 窗口管理，不复刻"。新 `sync_panel.pye` 表明原同步/多开实现并不依赖日常 exe，而是：Win32 低级钩子 + CDP（websocket 调试端口）后台注入 + PostMessage 回退 + 剪贴板同步 + 多开启动器（X5Game.exe / game_launcher.exe pywebview / Edge-Chrome `--app`）。建议 docs/13 将「日常 _guard_boot 的 `_patch_sync` 宿主补丁不复刻」与「同步器本身机制可基于 Playwright CDP 复现」区分记录；并吸收参数：仅主控前台生效、过滤注入事件、ESC 急停、主控徽标、滚轮混合派发、DPI 换算、剪贴板同步。
11. **#38 中枢拍卖参数补充**：
    - 补 `bindEndType==0` 判据（不看 `state`）、60s 保护期前 1s 开始尝试、禁拍/拍卖禁用立即停止、商品清单按区服独立保存、默认频率 4–16ms、建议多账号 200–500ms 错峰、同 IP 两级风控（拍卖惩罚/IP 惩罚）。
12. **#41 中枢送人头细节补充**：
    - 复活地点固定算法：**我方势力 2 级重生祭坛**（四势力通用，按当前角色势力判断）；优先城池选项（随机 1–4 级/6 级龙眠之地/5 级龙神之塔）；跨图寻路约 15–80 秒；购买复活需回读确认。
13. **#39/#40 神魂祈愿/试炼细节补充**：
    - 祈愿：每次前检查免费次数与祈愿令，都为 0 跳过；发送后回读确认额度减少；关闭结算界面。
    - 试炼：固定选左图；按今日剩余次数自动跑满；两模式（立即退出默认关闭 = 打满本场）。
14. **物品整理/物品统计/倍速/定时/配置存储 文档补充**：
    - 物品整理要求双方 VIP6、同服/跨服、目标单选+源多选+类别多选、可挂接中枢任务；物品统计 5 Sheet（魂核/中枢/背包/物品总/区服总）与 `present`+`canGive=1` 判据；倍速 1–150（应用/还原，新窗口继承）；定时每日各一次且需不睡眠；配置 `config.json` 自动保存、删除复位。
15. **上号器文档与最新 pye 的偏差提示**：
    - 上号器说明书 v7 仍写 ADL 授权（`ADLData\lic.dat`、`ADL清除授权.exe`），而最新 `login_manager.pye` 已用 `co_consts[358]` 替换为 **v3 授权**（`%PROGRAMDATA%\XLCore\v3\lic.core`，与日常共用；日常已激活直接放行）。docs/13 若引用上号器授权说明需注明版本差异（不复刻授权本身）。
    - 平台数量：说明书 v5 写"扩至 44 个"；最新 pye 在基线 44 外又追加了多个协议版（v14 猪猪游/旋风玩黄金极速、v17 畅玩青春极速、v21 28-昊天、v26 七里天使极速、v27 28-黄金老板、hy 会游黄金极速等，v25 的 28-黄金魂环服后被 v27 删除；另有七兔协议版基线补丁）。docs/13 不宜把 44 当作最新精确值。
    - 畅玩小号优先级：说明书称"小号名称优先于序号"，但 `capture_worker._cwsel_pick_row` 实现是"明确序号 > 纯数字名称当序号 > 名称精确 > 名称包含 > 第1行"。见 §7.2。
16. **`crash.log` 线索记录进 docs/13 §4**：
    - 建议在 docs/13 补充：日常侧存在 `D:\客户使用\_daily_boot.py` + PyCryptodome AES-GCM 文件校验，校验失败会报 `MAC check failed` / `程序文件校验失败，请重新下载完整安装包`；因此任何对原客户端文件的改动都会导致无法启动，复刻测试须独立目录、勿改原文件。
17. **坐标/模板文档**：`fallback_coords.json` 为空，无厂商坐标可校准；说明书也不含像素坐标。docs/13 中所有模板坐标仍应以本机实跑/运行时树为准，不应期待厂商兜底坐标。

### 7.2 对 replica 代码的修正/待办

1. **`replica/daily/tasks.py` 任务候选与顺序**：
   - `TASK_CANDIDATES` 仅 13 项，缺说明书明确列出的协议/面板任务（#22–#29、#31–#32、#34–#37 等）且顺序/编号与 42 项清单不一致；建议在 `TASK_CANDIDATES`/任务注册表补全 42 项映射（至少建立编号→名称→机制[模板/协议]→安全级别表），`DAILY_STEPS` 默认仍保持安全子集（当前仅签到/邮件/摇钱树，保守可保留）。
   - #19/#20/#21/#24 的模板链（`分解→批量分解→相同魂环保留一个→确认分解`、`魂环背包→魂环强化→强化10次` 等）与厂商协议语义不符，建议标为"非等价替代/仅降级探索"，并保持默认关闭；不要按此模板链推断厂商行为。
2. **`TASK_CANDIDATES` 中"摇钱树"步骤**：说明书明确摇钱树页内默认是"招财进宝"按钮，免费招财需仅在冷却结束且免费时点一次；当前 `TASK_CANDIDATES` `["摇钱树","免费招财","关闭弹窗"]` 与 `daily_free_steps` 逻辑需在实机校准「免费招财」按钮存在性（docs/13 已注明未点验证）。
3. **`ring_enhance_once` / `equip_enhance_once` 读取逻辑**：若 replica config 已解析这两个字段，确认语义为 `true=仅执行一次`、`false=强化至上限`（与说明书一致），不要反用为"默认关闭"。
4. **`进入游戏等待`**：说明书默认 10 秒；`tasks.py` `ENTRY` 首步硬编码 `wait 12000ms`。建议改为读取 config `enter_game_wait`（默认 10s），并保留 `wait_main` 作为落地判据（12s 仅可作兜底）。
5. **窗口尺寸**：273×519 在 `COORDS`/selfcheck 已固定，与说明书一致；新增坐标表时继续按该尺寸校验。
6. **`worldboss_cfg.ids` 20 vs 说明书 19**：在 `tasks.py`/config 解析处记录待核对 TODO，不要直接删/改数量，先以运行时树确认。
7. **背包清理**：`replica/daily/tasks.py` 尚未接入 20 项配置语义；建议补全 `backpack_cleanup_checked` 20 项 ID 映射与子选项（兽魂档位、魔晶/御之星尘），默认全部关闭、逐项显式开启，且出售类保持只处理系统判定可售项。
8. **`fallback_coords`**：不要在代码中假设厂商 `fallback_coords.json` 有内容或固定 schema；若 replica 需要兜底坐标表，应自定义 schema 并在 selfcheck 中校验。
9. **同步器（若纳入范围）**：可基于 Playwright `page.context.new_cdp_session(page)` / CDP `Input.dispatchMouseEvent` / `Input.dispatchKeyEvent` 实现多窗口同步（主控前台判断用 `window` 焦点/`page.evaluate(document.hasFocus())`，ESC 在页面注入 keydown 监听急停，剪贴板用 `navigator.clipboard`/CDP），不必依赖 X5Game.exe；但须注意：仅主控活动时同步、过滤自身注入事件、滚动/坐标需按视口换算；默认关闭/仅手动触发。
10. **上号器相关（若复刻范围扩展到登录抓包）**：
    - 平台小号选择：统一实现"序号/名称"优先级时，以实际平台为准——畅玩 `_cwsel_pick_row` 序号优先；说明书则称名称优先（可能针对其它平台或文档过时），建议按平台分别单测并记录差异，不要全局写死一种顺序。
    - 协议版失败行为：说明书明确"不回退浏览器（4399 除外）"；`_worker` 对 4399/7li/xms/zzy 有回退文案区分，新实现需按平台白名单控制回退，避免无效浏览器重试。
    - 直连链接 7 种类型、token/time/sign/gid/pid 参数与 `with_empty_imei`/`platCode=37wan` 等 4399/37 附加参数需与说明书链接类型表对齐（不要复制厂商协议签名/AES 实现）。
11. **授权/安全边界**：`login_manager` 的 `proto_*` 协议登录、AES/RSA 签名、授权/HMAC 校验属于厂商加密协议，建议 replica 不实现、不复刻；文档中只保留机制描述与边界声明。

---

## 8. 产物清单（全部位于 `open_verify/vendor_files/`）

| 产物 | 说明 |
|---|---|
| `report.md` | 本报告（中文） |
| `docx_小璃日常使用说明书.txt` / `.json` | 日常说明书解析（段落+表格；JSON 含 blocks/media） |
| `docx_小璃上号器使用说明书.txt` / `.json` | 上号器说明书解析 |
| `docx_features.json` | 结构化：42 项任务、20 项背包清理、14 条日常参数、链接类型、小号规则、变更表 |
| `coords_crosscheck.json` | 50 条坐标 + 2 条无按钮行的逐项核对；summary 标明 vendor 为空 |
| `pye_meta.json` | PYE1 格式说明、KEY、10 个文件校验/哈希/code object 数、伪源码 AST 校验 |
| `pye_meta_diff.json` | login_manager 版本链 diff（新增/删除/变更函数、行号、字符串增删；敏感串已脱敏）+ capture_worker 相同结论 |
| `base_library_listing.json` | 155 个 pyc 清单、magic、size、sha256 摘要 |
| `decoded_source_filenames.txt` | 解码源码文件名列表（含格式说明） |
| `pye_decoded/*.py` | 10 个文件的语法有效结构重建源码（gitignored） |
| `pye_decoded/meta/*.json` | 每个文件的完整函数结构/字符串/名称/行号指纹（gitignored） |
| `pye_decoded/strings/*.json` | 每个函数递归展开的字符串常量（gitignored；含厂商常量，勿外传/提交） |
| `tools/*.py` | 只读解析/分析工具脚本（parse_docx、docx_features、coords_crosscheck、pye_lib、pye_analyze、pye_strings、pye_diff、grep_meta） |

---

## 9. 安全与限制说明

- 解码后的 `.pye` 仅做静态结构分析，未执行任何 code object；`base_library.zip` 未执行。
- 报告与顶层 JSON 已脱敏：未输出真实 token、授权码、完整带 token 链接、厂商 AES/RSA/HMAC 密钥或盐；`pye_meta_diff.json` 中命中的敏感字符串已替换为 `<redacted vendor secret>`。`pye_decoded/` 目录被 `.gitignore` 的 `pye_decoded/` 规则忽略，其内部字符串常量包含厂商常量，属于本地分析产物，请勿提交到仓库或外传。
- 没有 Python 3.12 反编译器，`pye_decoded/*.py` 是结构重建源码而非逐句反编译；结论基于 code object 元数据（docstring、字符串常量、名称、行号、字节码长度与指纹）与版本 diff，已覆盖功能/流程/参数/差异需求。
- 说明书为厂商自述（v2.5.4 / v7），可能与真实客户端行为存在版本偏差（尤其上号器 v3 授权与平台数量）；凡标注"待核对"的均在 §7 给出验证建议。
