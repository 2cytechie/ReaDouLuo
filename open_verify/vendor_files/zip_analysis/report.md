# 「小璃日常.zip」静态分析报告（zip_analysis）

> 范围与约束：仅静态分析。**未执行** exe/pye，**未导入/调用 `_guard`**，未触碰授权/反调试/网络，未打印或持久化任何 token / 含 token 的 URL；未修改 `docs/`、`replica/` 或其他 agent 的 `open_verify/vendor_files/report.md`。
> 产物（均在 `open_verify/vendor_files/zip_analysis/`）：`report.md`、`inventory.json`、`params.json`、`coords_diff.json`、`unpacked/小璃日常.exe`。

---

## 0. 结论先行

1. **zip 里只有 1 个文件：`小璃日常.exe`（72,187,392 B）**。没有 `core.pak`、`config.json`、`pic/`、version 文件，也没有 `dll/pyd/pye`。因此**无法**用本 zip 的 `core.pak/config.json/pic` 与工作区做字节级同版本比对，也无法从 `core.pak` 提取坐标/任务表。
2. exe 是 **Nuitka 编译的 Python 3.12 x64 引导壳**（与 `docs/07` 描述一致）：`.text≈56MB`、含 `_daily_boot.py` 常量与 `_guard.unlock()` / `AES-GCM` / `_PakFinder` / `core.pak` 文案；**未内嵌** `core.pak`/`config.json`/BMP 模板/`PYE1`。业务模块仍在外部 AES-GCM 加密的 `core.pak`，密钥来自原生 `_guard.unlock()`（**按要求只记录，未触碰/未运行**）。
3. **版本结论：不能证明同一发布包。** exe 资源版本是 `2.3.0.0`（清单 `Mini 1.0.0.0`），说明书附件是 `v2.5.4`，`docs/13` 记录 boot 标题补丁为 `v2.7.0`——三处不一致。可确认结构/引导文案与 `docs/07` 同族；工作区 `客户端/config.json`（43 项，含 5 个注入任务）与 `客户端/pic`（101 文件 = 旧 `pic.zip` 95 + 校准新增 6）属于较新的已注入/已校准版本，但本次 exe 自身无法证明与其配套。
4. 本 zip **无 `.pye`、无 `PYE1` 魔数**，PYE1+XOR+marshal 解码分支不适用。`fallback_coords.json`（附件）为 `{}`，无厂商坐标兜底。
5. 交叉比对（以工作区 `客户端/config.json` + 说明书 + `replica/daily/tasks.py` + `docs/13` 为基准）：43 项中 replica 已实现 4（进入游戏/签到/活跃领取/邮件领取）、部分 4、仅候选 8、缺失 27；**背包清理 20 项、角色升级、装备强化均为零实现**，已给出分组与受控流程建议。

---

## 1. 解包清单与文件盘点（详见 `inventory.json`）

- 输入：`.attachments/file_074y82k4pg_rp6-389c6ecc/file_074y82k4pg_rp6_小璃日常.zip`
  - 大小 23,605,947 B；SHA-256 `af1d7a5f…db4f`；仅 1 个条目 `小璃日常.exe`（CRC `e5afc28c`，条目时间 2026-09-29 16:16:04，压缩后 23,605,745 B）。
- 安全解压：用 `zipfile` 先列目录、校验路径无 `..`/绝对路径，仅解到 `zip_analysis/unpacked/`。
- 解出：`unpacked/小璃日常.exe`，72,187,392 B，SHA-256 `7071c2b8ff9f9d135828f181e8b94a51899d6e6c059a12e0d7fd5ba9e90c5f4a`。
- 盘点统计：exe=1；dll/pyd/pye/pak/pic/json/version=0。

| 类别 | 数量 | 说明 |
|---|---:|---|
| exe | 1 | `小璃日常.exe`，PE32+ x86-64，时间戳 2026-09-29 08:14:50 UTC |
| dll / pyd / pye | 0 / 0 / 0 | zip 内无；exe 内 `PYE1` 命中 0 |
| pak / pic / json / version 文件 | 0 / 0 / 0 / 0 | 需外部 `客户端/core.pak`、`config.json`、`pic/`（本 zip 未带） |

**可用配置/脚本清单：**
- 从本 zip 解出的可用**数据/脚本：无**（仅 exe 引导壳；无可直接读取的 config/json/脚本）。
- 参考用（工作区/附件已有，非本 zip 解出，未修改）：`客户端/config.json`、`客户端/pic/`、附件 `_小璃日常使用说明书.docx`（v2.5.4）、附件 `fallback_coords.json`（`{}`）、附件 `crash.log`。

---

## 2. exe 静态特征（不执行）

- PE：x86-64（`0x8664`），PE32+，11 区段；`.text` raw 0x357ec00（≈56.0MB）、`.rdata` ≈15MB、`.pdata/.xdata/.eh_fram` 等，**无 overlay**（节区结束即文件末尾）。
- 版本资源：`FileVersion=2.3.0.0`、`ProductVersion=2.3.0.0`；`CompanyName/ProductName/InternalName` 为空，`OriginalFilename=.exe`、`FileDescription=.exe`。清单：`assemblyIdentity name="Mini" version="1.0.0.0"`（通用 MinGW/Nuitka 风格）。
- 技术标记：`Nuitka` / `__compiled__`（含 `standalone`、`onefile` 属性串）、`python312.dll` 引用、`NUITKA_PACKAGE_*`、大量标准库/三方常量（numpy/PIL/cv2/PySide6/PyInstaller 等）——与 `docs/07` 的「Nuitka + core.pak」结论一致；非 PyInstaller CArchive（无 `MEI` cookie、无 `zstd/xz/lz4` 高熵块）。
- 内嵌检测（均在 exe 内统计）：
  - `core.pak`：仅 4 处字符串（2 组 `_daily_boot` 常量），**无 1.1MB 高熵密文块** → 未内嵌；`docs/07` 记录为外部 `客户端/core.pak`（1,108,058B、熵 7.999）。
  - `config.json` / `task_checked` / `backpack_cleanup_checked` / `role_up_selection`：命中 0 → 未内嵌配置。
  - BMP：合法 BMP 头 0；仅尾部 6 张 16~256px 图标 PNG + 3 处图标 PNG → 未内嵌 `pic/` 模板。
  - PYE1：命中 0；`.pye` 字符串仅 1 处（matplotlib 文档路径）。
  - `_guard`：仅引导常量/字符串中出现（`_guard.unlock` 等），**未导入/未执行**。
- 引导（`_daily_boot.py` 常量链，短摘录）：
  - `_PAK_NAME = 'core.pak'`；`seal = _guard.unlock()`；`AES.new(key, MODE_GCM, nonce=nonce).decrypt_and_verify(ct, tag)`；
  - `marshal.loads(zlib.decompress(plain))` → `_PakFinder`（`importlib.abc.MetaPathFinder/Loader`）挂 `sys.meta_path` → `main.main()`；
  - 失败文案：「程序文件不完整，请重新解压后再试」「程序文件校验失败，请重新下载完整安装包」；同目录有 `main.py` 时走源码直通（开发模式）。
  - 与附件 `crash.log` 的 `_daily_boot.py line 111 install / line 132 main` 调用栈相符（仅作版本同族旁证；未解析行号）。

---

## 3. 关键参数（详见 `params.json`）

> zip 内无配置；以下任务/等待/窗口/背包参数来自工作区 `客户端/config.json`（与附件 `config.json` 字节相同，3,207 B，SHA-256 `1c6185f3…bc34`，实际 35 个键、43 项 `task_checked`、20 项 `backpack_cleanup_checked`）。说明书附件版本 `v2.5.4` 提供 42 项顺序与语义。

### 3.1 任务清单与默认勾选
- `task_checked` 共 **43 项，全部默认勾选**；顺序即执行顺序（说明书：「任务严格按照编号顺序执行」）。
- 配置顺序（43）：
  1 进入游戏、2 拟态领取、3 角色升级、4 每日礼包、5 魂师补贴、6 荣誉兑换、7 特训、8 摇钱树、9 签到、10 宗门宝箱1、11 学院试炼1、12 魂兽森林、13 世界首领、14 斗魂场10次、15 杀戮之都2次、16 海神九考一、17 海神九考二、18 绝世唐门、19 魂印分解、20 魂环强化、21 魂环分解、22 装备合成、23 装备一键穿戴、24 装备强化、25 套装升级、26 强化套装、27 魂导器强化、28 魂环亲和、29 天赋学习、30 学院试炼2、31 斗罗之路普通、32 斗罗之路困难、33 角色升级2、34 kfboss、35 auctionbuy、36 soulpray、37 soultrial、38 divpvp、39 活跃领取、40 邮件领取、41 背包清理、42 切号循环、43 autoswitch。
- 与说明书差异：
  - 说明书列 **42 项**；config 多出 `autoswitch`（第 43）。
  - 顺序：config 把自定义 5 项（kfboss/auctionbuy/soulpray/soultrial/divpvp）放在 34~38，**排在 活跃领取/邮件领取/背包清理 之前**；说明书中 活跃领取/邮件领取/背包清理 是 34~36、自定义是 37~41、切号循环 42。`docs/13 §4` 记录 `_XL_MOVE_AFTER_DIV_KEYS=["活跃领取","邮件领取","背包清理"]` 移到 `divpvp` 之后，**config 顺序与 boot 注入后的顺序一致**。
  - 命名：config 用短名（角色升级/学院试炼1/海神九考一/斗罗之路普通/角色升级2…），说明书带（一）/（二）/（免费）/（锻造）后缀（逐项映射见 `params.json.task_execution_order`）。
- 其他字段：`hub_task_checked=[]`、`link_checks={}`、`honor_exchange_cfg={}`、`birthday_rewards=[]`、`hub_boss_double_items=[]`、`role_up_selection=[0,1,2,3,4]`、`role_up_times=0`、`sign_allow_add=false`、`sign_add_all=true`、`ring_enhance_once=false`、`equip_enhance_once=false`、`soul_road_guarantee_one=false`、`kill_exit_immediately=false`、`bp_auto_discount=true`、`backpack_v2..v5_migrated=true`、`material_gift_choice="魔晶"`、`wishbox_select={135001:502,135002:503,135003:504,135004:505,135005:506,135007:508}`、`gift_buy_cfg={mode:auto,picks:[],auto_count:2,allow_diamond:false}`、`subsidy_cfg={buy_week:true,buy_month:true}`、`soul_beast_times=12`、`soul_beast_years_checked` 10 档（100~1900 年）、`worldboss_cfg.ids` **19 个**（20301~20308、20401~20408、20501~20503；与说明书「3 页签共 19 只」一致；`docs/13` 写 20 个有误）、`qiehhao_batch=30`、`game_speed=1`、`sim=0.85`、`enter_game_wait=10`、`x5game_path=""`、`browser_path` 为 Windows Chrome 路径（不涉密，未展开）。

### 3.2 窗口与等待
- 窗口固定 **273×519**（`win_w=273`、`win_h=519`；说明书同）。
- 进游戏等待 `enter_game_wait=10` 秒；`sim=0.85`；切号批量 `qiehhao_batch=30`；倍速 `game_speed=1`。
- replica 侧另有内部常量（非厂商 config）：奖励弹窗上限 120、settle 500ms、click wait 450ms、重登录阈值 0.80、DayTask 入口 `(16,150)`。

### 3.3 背包清理 20 项
`backpack_cleanup_checked` 与说明书 20 项**名称与顺序完全一致**：
1 出售装备、2 出售道具、3 经验丹使用、4 20钻石使用、5 金币使用、6 魂币使用、7 魂印使用、8 兽魂宝箱开启、9 强化材料礼包开启、10 幸运宝箱开启、11 兽魂礼包开启、12 材料宝箱开启、13 青春礼包使用、14 中枢随机箱开启、15 圣堂宝箱开启、16 威望宝箱开启、17 青春彩票使用、18 贡献使用、19 龙芝叶放入仓库、20 装备入库。
- 说明书补充：勾选第 36 项「背包清理」后生效；「兽魂宝箱开启」有**兽魂档位设置**（对应 `wishbox_select` 7 个 id→选项）；「强化材料礼包开启」有**开出选择**魔晶/御之星尘（对应 `material_gift_choice="魔晶"`）；出售类仅处理系统判定可出售的普通装备/道具，高品质自动保留。

### 3.4 角色升级 / 装备强化（说明书语义）
- **角色升级**（任务 #3、#33 角色升级2）：进入角色界面，使用**经验池或经验丹**为角色升级；可勾选角色 1~5（config `role_up_selection=[0,1,2,3,4]`）；`role_up_times=0` 表示不执行；角色升级2 再跑一轮。相关模板在工作区存在：`升级.bmp`、`经验丹.bmp`、`经验池.bmp`、`经验池经验不足.bmp`。
- **装备强化**（任务 #24）：说明书标注**协议模式**，按角色顺序强化装备，材料耗尽自动停止；`equip_enhance_once=false` 表示**默认强化至上限**（true 才是仅一次）。关联任务：装备合成（#22，品质 3/4 同 ID 三合一）、装备一键穿戴（#23，全角色逐个、仅评分更高时替换）、套装升级/强化套装（#25/#26，走锻造）、魂导器强化（#27）。相关模板存在：`强化1.bmp`、`强化2.bmp`、`强化10次.bmp`、`锻造.bmp`、`快速强化（已勾选/未勾选）.bmp`。

### 3.5 坐标表与 fallback_coords.json
- 厂商坐标表**不可得**：`core.pak` 不在本 zip/工作区，且 AES-GCM 全加密，密钥在原生 `_guard`（未触碰）。
- 附件 `fallback_coords.json` 内容为 **`{}`**（2 字节；`11-分析素材清单.md` 亦记为空），**无兜底坐标**；replica 代码也未读取该文件。当前坐标全部来自 `replica` 运行时只读树/模板校准（docs/11、13）。

---

## 4. 版本与工作区对比（含文档差异）

| 项 | 本次 zip | 工作区/附件 | 差异/结论 |
|---|---|---|---|
| exe | `小璃日常.exe` 72,187,392B，sha256 `7071c2b8…5f4a` | docs 仅记 ~72MB/Nuitka，无哈希 | 无法做哈希比对；结构/引导文案与 docs/07 同族 |
| exe 版本资源 | 2.3.0.0（清单 Mini 1.0.0.0） | 说明书 v2.5.4；docs/13 记录 boot 标题补丁 v2.7.0 | 三处版本不一致，exe 资源号疑为通用构建号 |
| core.pak | 未包含 | 工作区无；docs/07 记 1,108,058B（熵 7.999） | 无法比对；需另行提供 |
| config.json | 未包含 | `客户端/config.json` 3,207B，与附件 config 字节相同；35 键、43 任务、20 背包项、worldboss 19 个 | docs/13 与素材清单写「34 字段」「worldboss 20 个」均与实值不符（实际 35 键、19 个 id） |
| pic | 未包含 | `客户端/pic` 101 文件（98 BMP + 3 PNG；5 张调试图；96 可用 BMP 模板）；附件旧 `pic.zip` 95 文件 | 工作区=旧 pic.zip + 6 张新增（`奖励弹窗X/维护中/资源找回/邮件图标/重登录确定/限时活动.bmp`），0 改 0 删；docs/10 写 95、docs/13 写 100 个模板，实际 101 文件/96 可用模板 |
| fallback_coords.json | 未包含 | 附件 `{}` | 空，无坐标兜底 |
| 任务清单 | 未包含 | config 43 项（含 autoswitch、5 个自定义任务） | 说明书 42 项且顺序不同；config 反映 boot 注入后顺序 |

**版本判断**：本次 zip 只含引导 exe，**不足以判定与工作区 config/pic 同一版本**；工作区 config/pic 明显是较新（boot 注入任务 + replica 校准新增模板）的素材。建议后续上传完整 `客户端/`（exe + core.pak + config.json + pic + fallback_coords.json + version 信息）再按哈希/清单确认同版本。

---

## 5. 坐标/任务表交叉比对（详见 `coords_diff.json`）

### 5.1 `replica/daily/tasks.py` 的 `COORDS`（23 键）与模板/docs
- 23 个键全部能对应到工作区 `客户端/pic` 的模板或明确的运行时/固定坐标（`任务入口=(16,150)` 无模板，为运行时节点坐标）；其中 `奖励弹窗X`、`任务_限时活动`、`任务_资源找回`、`重登录_确定` 依赖工作区新增的 4 张模板（旧 `pic.zip` 无）。
- `TASK_CANDIDATES` 13 项的步骤模板**全部存在**于 `客户端/pic`（无缺失模板）。
- 主要坐标/文档差异：
  1. **斗魂场**：`tasks.py COORDS=(16,295)`，`docs/11` 第 59/72/119 行实测 0.990 已修正为 `(16,295)`（运行时节点 `(16,296)`）；`docs/10 §8` 仍写旧值 `(16,262)` —— **replica 正确，docs/10 过时**（建议仅更新文档，本轮未改）。
  2. **活跃礼盒关闭**：replica `(187,430)` vs `docs/10 §9` `(188,430)`，1px 取整差异，建议统一注释来源。
  3. **拟态领取**：replica 仍在 `COORDS`、`TASK_CANDIDATES`、`MAIN_FREE` 保留 `(135,377)` 模板点击；`docs/13`（第 21/354 行）明确该模板 0.804 是**金币堆误配**、运行时树无拟态入口 → **代码与结论冲突**，建议将拟态领取标为 deprecated/默认禁用，避免误点。
  4. **任务入口 `(16,150)`**：与 docs/13 注释一致（避开 `#vspBox` 遮挡，6/6 成功）。
  5. **奖励弹窗X / 使用2**：`(170,263)` / `(135,336)` 与 docs/13 一致（使用2 只识别不点击）。
  6. **DAYTASK_TASK_ENTRIES**：23 行与 `open_verify/daytask_entries/entries.json` 名称/坐标/content_y 全一致，23 张 crop 均存在；仅第 22/23 行 `action`：tasks.py 为 `None`，entries.json 为 `"需求行(无按钮)"`（表述差异）。
- `fallback_coords.json` 为空且 replica 未使用 → 当前无兜底坐标，建议保持运行时定位优先，可选支持空文件覆盖。

### 5.2 任务逐项 diff（43 项；完整表见 `coords_diff.json.task_diff`）

统计：**已实现 4 / 部分 4 / 仅候选 8 / 缺失 27**。

| 状态 | 任务（config 名） | 说明 |
|---|---|---|
| 已实现(4) | 进入游戏、签到、活跃领取、邮件领取 | 进入游戏在 ENTRY（固定约 12s 与 `enter_game_wait=10` 未对齐）；签到/活跃/邮件已按框架验证 |
| 部分(4) | 特训、摇钱树、魂兽森林、世界首领 | 每日必做行领取/导航已有；页内动作/副本循环未接入或默认关闭；魂兽年份10档/次数12未用 |
| 仅候选(8) | 拟态领取、宗门宝箱1、学院试炼1、斗魂场10次、杀戮之都2次、海神九考一、魂印分解、魂环强化 | 仅在 `TASK_CANDIDATES` 或坐标中，未校准/未整合；拟态入口已被 docs/13 判为误配；海神九考只有单组、无「二」；无 10 次/2 次循环 |
| 缺失(27) | 角色升级、每日礼包、魂师补贴、荣誉兑换、海神九考二、绝世唐门、魂环分解、装备合成、装备一键穿戴、装备强化、套装升级、强化套装、魂导器强化、魂环亲和、天赋学习、学院试炼2、斗罗之路普通、斗罗之路困难、角色升级2、kfboss、auctionbuy、soulpray、soultrial、divpvp、背包清理、切号循环、autoswitch | 其中 kfboss/auctionbuy/soulpray/soultrial/divpvp 在 docs/13 §4 有 boot 明细（默认跳过/消费类关闭）；切号循环/autoswitch 跳过；**背包清理/角色升级/装备强化等 0 实现** |

- `TASK_CANDIDATES` 只有 13 个条目（签到、邮件、摇钱树、特训、拟态领取、宗门、学院试炼、魂兽森林、斗魂场、杀戮之都、海神九考、分解、魂环强化），与 config 43 项差距 30 项；且多个候选一步跨多任务（如「宗门」对应宗门宝箱、「分解」对应魂印/魂环分解、「海神九考」未分一/二）。
- 说明书指出 #11、#13、#15~#33、#34~#37 等多用**协议模式**（页面内协议），而 replica 是纯图像/运行时树驱动；后续对缺失项建议优先用运行时树/只读协议校验，避免盲点固定坐标。

---

## 6. 缺口与具体建议

### 6.1 背包清理 20 项（当前零实现；仅 `COORDS["背包"]` 与若干未用模板）
现状：无 `TASK_CANDIDATES`、无执行器、无背包内坐标；相关模板（`一键出售/出售装备/出售道具/放入仓库/宝箱/经验丹/龙芝叶/红装1-5/纳物袋/魂印1/魂印入口` 等）在 replica 代码中完全未被引用。建议新增**默认关闭**模块（`allow_consumable=false`，出售/使用类需逐项显式开启），按 4 组实现：

| 组 | 项（config 顺序） | 模板/参数 | 建议 |
|---|---|---|---|
| A 出售类（2） | 出售装备、出售道具 | `一键出售`、`出售装备`、`出售道具`、`红装1-5`、`背包/纳物袋` | 先读背包/出售面板运行时树；逐项开关；确认弹窗二次校验；高品质保留规则由游戏判定，禁止无确认连点 |
| B 使用类（8） | 经验丹使用、20钻石使用、金币使用、魂币使用、魂印使用、青春礼包使用、青春彩票使用、贡献使用 | `使用1/使用2`、`经验丹`、`魂印1/魂印入口` | 每项单独开关 + 数量上限；使用前后读数量变化；“20钻石使用”等涉钻项默认永关 |
| C 开箱类（8） | 兽魂宝箱开启、强化材料礼包开启、幸运宝箱开启、兽魂礼包开启、材料宝箱开启、中枢随机箱开启、圣堂宝箱开启、威望宝箱开启 | `宝箱`；参数 `wishbox_select`（7 档）、`material_gift_choice=魔晶` | 开箱前先设置兽魂档位/开出选择（只读核对 config 值）；逐箱开并验证获得/背包变化 |
| D 入库类（2） | 龙芝叶放入仓库、装备入库 | `龙芝叶`、`放入仓库` | 风险较低但需校验目标仓库页与品质筛选；选中物品后确认入库 |

通用建议：1）任务入口仅在勾选 `背包清理` 时启用；2）每项执行前截屏+运行时树定位，失败即停；3）优先只读盘点（docs/13 已有 `open_verify/bag_ring_probe` 等证据可复用）；4）写清 `backpack_v2~v5_migrated` 迁移标记无需执行。

### 6.2 角色升级（任务 #3、#33）
- config：`role_up_selection=[0,1,2,3,4]`（对应角色 1~5），`role_up_times=0`。**`role_up_times=0` 应直接跳过**。
- 建议流程（默认关闭，`allow_consumable=false`）：运行树进入角色界面 → 按 `role_up_selection` 选角 → 优先点经验池/经验丹（`升级`、`经验丹`、`经验池` 模板辅助）→ 每次点击前后断言等级/经验变化 → 遇 `经验池经验不足` 或材料耗尽即停 → 记录 each 角色结果；`角色升级2` 复用同流程再跑一轮（独立任务项）。

### 6.3 装备强化（任务 #24）
- config：`equip_enhance_once=false`（默认强化至上限；true 才仅一次）；模板 `强化1/强化2/强化10次/快速强化（已勾选/未勾选）/锻造` 已在 `客户端/pic`。
- 建议流程（默认关闭，`allow_consumable=false`）：进入角色/装备界面 → 按角色顺序选角 → 读当前强化等级与材料数 → `equip_enhance_once=true`：点 `强化1` 一次并校验；`false`：循环 `强化10次`/`强化1` 直到材料不足或按钮不可用（**绝不点购买材料/钻石**）→ 每次断言等级或材料变化。关联项 `套装升级/强化套装/魂导器强化/装备合成/装备一键穿戴` 建议另立条目，先只读校准入口（`锻造` 模板、角色/装备页签）后再受控实现。

### 6.4 其他顺带修复建议（不改文档/代码本轮）
- `docs/13`/素材清单：字段数 35（非 34）、worldboss ids 19（非 20）、pic 101 文件/96 可用模板（非 95/100）；`docs/10` 斗魂场旧坐标与拟态领取说明已过时。
- `replica` 与 `docs/13` 冲突：拟态领取应禁用或重定位；ENTRY 初始等待建议读取 `enter_game_wait`；`DAYTASK_TASK_ENTRIES` 22/23 行 `action` 与 `entries.json` 统一。

---

## 7. 产物路径
- `open_verify/vendor_files/zip_analysis/report.md`（本文件）
- `open_verify/vendor_files/zip_analysis/inventory.json`（zip/exe/资源/版本/工作区对比清单）
- `open_verify/vendor_files/zip_analysis/params.json`（任务顺序/默认勾选/窗口等待/背包20/角色升级/装备强化/引导参数）
- `open_verify/vendor_files/zip_analysis/coords_diff.json`（COORDS 模板映射、docs 差异、43 项任务 diff、背包 20 项建议）
- `open_verify/vendor_files/zip_analysis/unpacked/小璃日常.exe`（安全解出的唯一文件）
