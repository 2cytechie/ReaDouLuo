# ReaDouLuo 斗罗大陆日常助手

复刻「斗罗大陆 H5」类辅助工具的两条能力线：

- **上号器（login → 直连链接）**：平台账号浏览器登录 → 抓 `token/time/sign` → 拼成可直开进游戏的直连链接。
- **日常（图像驱动）**：拿直连链接开窗进游戏 → OpenCV 模板匹配点击 → 自动做日常任务。

> 仅用于**本人有权控制**的账号；游戏自动化通常违反用户协议，风险自担。
> 不内嵌厂商密钥、不绕过授权、不做反检测规避。

## 三步直接使用（普通用户无需预装 Python）

1. **解压**：把源码便携包 zip（`ReaDouLuo-src-v1.5.zip`）解压到任意英文短路径目录（保持 `客户端/pic` 模板与 `客户端/config.json` 在同级；包不含 `.venv`、`open_verify`、`链接*.txt`、日志、`build/dist`、`.git`）。
2. **安装**：双击 `install.bat`——全自动完成：检测 `py -3` / `python` / `py`（要求 3.10+）→ 没有则 `winget` 静默安装 Python 3.12，winget 不可用则下载 python.org 官方 3.12 amd64 安装包静默安装并刷新 PATH → 创建 `.venv` → 安装依赖（默认清华源，失败回退阿里云/官方源）→ 下载 Chromium（默认国内镜像，失败回退官方源/改用系统 Chrome）；全程中文分步提示，失败写 `install.log` 并给出原因与手动方案。
3. **启动**：双击 `启动控制台.bat`（等同 `python -m replica.gui`），浏览器打开 `http://127.0.0.1:8760/`；在界面顶部粘贴本人有权控制的账号直连链接并保存，勾选步骤后先试运行预览或开始真实运行。

- 安装失败：双击 `诊断.bat` 生成 `诊断.txt`（系统/Python/venv/依赖/Chromium或Chrome/端口占用，已修复 v1.4 中途退出导致内容截断的问题），连同 `install.log` / `绿色启动.log` 一起排查；绿色版故障见 docs/14 §7.5。
- 绿色便携版（`ReaDouLuo-green-v1.5.zip`，约 15.7MB，sha256 见下方“交付校验”）：内置 Windows 嵌入式 Python 3.12.10 + **现代 pip 26.3.1（已预装到 `python\Lib\site-packages`，并附 `wheels\pip-*.whl` + `bootstrap_pip.py` 离线兜底）** + 源码/93 模板，**不再使用旧版 get-pip.py**（v1.4 启动失败根因：旧 get-pip 内嵌 pip 20.3.4 在 Python 3.12 上因缺 `distutils` 报 `ModuleNotFoundError`）；解压到英文短路径后双击 `绿色启动.bat`；首次启动需联网安装 Python 依赖（约 100MB）与 Chromium（约 150MB；若已有系统 Chrome 会校验失败后自动改用并默认选中 `channel=chrome`），首次完成后写 `python\.green_ready`，之后可离线启动；详细说明见 docs/14 §1.5 / §7.5。
- 精简绿色版（`ReaDouLuo-slim-v1.5.zip`，< 1MB；无嵌入式 Python/wheels；备选）：保留源码 + 93 模板/config + `绿色启动.bat`（精简版模板 `packaging/绿色启动_精简版.bat`），首次运行自动检测 `py -3`/`python`/`py`（3.10+），没有则 `winget` 或下载 python.org 3.12.10 amd64 安装包静默安装并刷新 PATH → 创建 `.venv` → 依赖（清华→阿里云→官方源）→ Chromium（国内镜像→官方源→系统 Chrome）→ 启动控制台；适合完整绿色包下载慢/失败时使用（首启需联网下载 Python/依赖/浏览器）。
- **交付校验**（英文文件名，位于 `/workspace` 根目录，同名 `.sha256` 文件）：
  - `ReaDouLuo-green-v1.5.zip`（完整绿色包，15,699,391 字节 / 717 文件，约 15.7MB）：`sha256:0070b13331e8d9e30649af70017a5061cc10ad6aef1cf03dcf60f4f39331f48e`；
  - `ReaDouLuo-slim-v1.5.zip`（精简绿色包，760,766 字节 / 167 文件，约 0.76MB，优先下载）：`sha256:14af5938a798a50050db713098cdca32e97ff3fb392547c100ed6ad07808637a`；
  - `ReaDouLuo-src-v1.5.zip`（源码便携包，756,906 字节 / 166 文件，约 0.76MB）：`sha256:e271d291f7fd8cfd3757eaf923c10e2ca5f1ffc8cf21a8746150797cd52bb799`。
- **模板恢复说明**：本轮沙箱重建丢失 gitignored 的 `客户端/` 后，已由附件 `pic.zip` 恢复 90 个真实模板 + `config.json`，补齐 93 个模板（`奖励弹窗X`/`邮件图标`/`资源找回` 为现有真实模板派生的替代图，详见 docs/14 §1.5）；`selfcheck` 192 项通过。
- **Windows 实机未验证提示**：v1.4 启动失败日志已在 Linux 侧完整复现并定位（解码旧 get-pip 内嵌 pip 20.3.4 → `pip/_internal/cli/cmdoptions.py:18 from distutils.util import strtobool` 在无 distutils 环境报错），v1.5 修复分支已做静态/桩模拟与 `bootstrap_pip.py` 实际解压运行验证（`python packaging/verify_install_bats.py --green-zip ... --slim-zip ...`），但 Windows 上运行 `install.bat`/`绿色启动.bat`/`诊断.bat` 仍待实机首次确认。

> Linux/命令行等价：`pip install -r requirements.txt && python -m playwright install chromium && python -m replica.gui`。
> 详见 [docs/14](docs/14-最终使用文档.md) §0「直接使用（源码便携包）」、§1.1 Windows 一键脚本、§1.5 安装链路/诊断/绿色版与 §1.2。

## 快速开始

Windows：双击 `install.bat`（建 `.venv` + 装 `requirements.txt` + 下载 Chromium），
在 `链接.txt` 填好链接后双击 `run.bat` 跑完整 35+5=40 步日常（详见 [docs/14](docs/14-最终使用文档.md) §1.1）；
或双击 `启动控制台.bat` / 运行 `.venv\Scripts\python.exe -m replica.gui` 打开本地 Web 控制台（详见 docs/14 §0 / §1.2 / §1.3）。
无人值守定时可运行 `packaging\create_scheduled_task.bat`（schtasks 注册每日任务，调用 `run_scheduled.bat`，跑完写日志与汇总）。

Linux：

```bash
pip install -r requirements.txt
python -m playwright install chromium
python -m replica.gui                              # 本地 Web 控制台（自动开浏览器，默认 127.0.0.1:8760）
python -m replica.cli catalog                     # 看平台目录/可驱动平台
python -m replica.cli open --file 链接.txt --keep  # 打开直连链接
python -m replica.cli daily --file 链接.txt --calibrate out.png   # 日常：验证自动进游戏
python -m replica.cli daily --file 链接.txt --headless --enter \
  --max-popup-rounds 10 --click "@16,150" --end-shot out.png       # 只读：进游戏→关弹窗→打开DayTaskPanel截图
python -m replica.cli daily --file 链接.txt --headless --daily-run --dry-run \
  --from-config 客户端/config.json                 # 按 config task_checked(43) 映射步骤，未映射项明确列出跳过
python -m replica.cli daily --file 链接.txt --headless --daily-run \
  --entry-retries 3 --entry-retry-delay 5 --step-interval 2        # 入口失败延时重试 + 步骤间隔
python -m replica.scheduler status                # 定时配置/下次运行/调度日志
python -m replica.daily.selfcheck -v              # 离线回归：py_compile/模板/坐标/各模块离线自检
```

桌面版打包（PyInstaller onedir，Windows）：`build.bat`（可选 `build.bat bundle` 附带便携 Chromium），
配置在 `packaging/ReaDouLuoGUI.spec`，目录/离线 zip 校验脚本 `packaging/verify_dist.py`（`--self-test` 可离线自检），
分发/体积/首次运行/离线 zip 说明见 [docs/14](docs/14-最终使用文档.md) §8 与 §8.5。
功能进度盘点（以 docs/13 覆盖表 43 项为准）见 [docs/13](docs/13-全功能复刻覆盖表.md) §9：
已验证 28/43（65.1%）、未验证 12/43（27.9%）、未实现 3/43（7.0%，均已在 `combat_plan.FEATURE_DECISIONS` 写明 deprecated/付费禁用/依赖 exe 原因）；已实现合计 40/43（93.0%）。
默认序列已扩展为 **35+5=40 步**（新增斗魂场/杀戮之都/学院试炼/海神九考/魂环分解，含时间窗口、次数门禁、结算等待上限、顶号恢复与失败隔离）。

离线功能补充（详见 docs/13 §8.18 / docs/14 §1.3 / §5.6）：
- **定时运行**：内置 `replica/scheduler.py` 调度器（每日多个时间、GUI 开关/时间设置、`schedule.json`、`open_verify/scheduled/scheduler.log` + `last_run.json`），另提供 `packaging/create_scheduled_task.bat` + `run_scheduled.bat`（Windows schtasks）。
- **config 勾选决定步骤**：读取 `客户端/config.json` 的 `task_checked`（43 项）映射到现有步骤，未映射项列出原因并跳过；GUI 展示映射并允许手动覆盖，CLI `--from-config/--task-override`。
- **稳定性与报告**：入口失败延时重试 N 次（`--entry-retries/--entry-retry-delay`）、步骤间间隔（`--step-interval`）；每次运行自动导出 `report.json`/`report.csv`（每步状态/耗时/截图路径）。
- **GUI**：运行历史列表（重启后仍可见）、导出 JSON/CSV 按钮、日志下载、定时设置、映射卡片、稳定性选项；`selfcheck -v` 全部通过（177 项，py_compile 32 个 .py）。

> ⚠️ 日常的模板图片（`客户端/pic`）**不在此仓库**（游戏素材+体积）。请自备，
> 或改 `replica/daily/matcher.py` 的 `PIC_DIR`。详见 [HANDOFF.md](HANDOFF.md) §2 / §11。
>
> `replica.daily.selfcheck` 是离线回归检查（不启动浏览器/不联网）：检查 py_compile、模板可加载、
> 步骤引用模板存在、坐标在 273×519 范围内。改动 `replica/daily/` 后请先跑一遍。
> 实跑只读验证记录见 [docs/11-实跑验证记录.md](docs/11-实跑验证记录.md)，
> 明早交接与一键命令见 [docs/12-早间交接清单.md](docs/12-早间交接清单.md)。

## 文档

- **[HANDOFF.md](HANDOFF.md)** — 项目交接文档：架构、状态、踩坑、坐标表、TODO。**接手请先读它。**
- **[docs/14-最终使用文档.md](docs/14-最终使用文档.md)** — 最终使用文档（安装/Windows 脚本/链接文件/常用命令/35 步含义/安全边界/未验证项/故障排查）。
- `docs/` — 逆向与复刻全部文档（`docs/README.md` 为索引）。
- `replica/README.md` — 上号器复刻细节。

## 目录

```
replica/            源码（cli / 上号器 / 日常引擎 / 定时调度 scheduler.py / 报告 report.py / gui 本地 Web 控制台）
packaging/          PyInstaller onedir 打包配置 + verify_dist.py + create_scheduled_task.bat（Windows schtasks）
build.bat           Windows 桌面版一键打包脚本
run_scheduled.bat   Windows 无人值守定时运行脚本（由任务计划调用）
docs/               逆向与复刻文档
HANDOFF.md          交接文档
```

## 合规

见 [HANDOFF.md](HANDOFF.md) §1。直连链接 / token 是登录凭据，勿外传。
