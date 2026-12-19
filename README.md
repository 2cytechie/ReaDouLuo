# ReaDouLuo 斗罗大陆日常助手

复刻「斗罗大陆 H5」类辅助工具的两条能力线：

- **上号器（login → 直连链接）**：平台账号浏览器登录 → 抓 `token/time/sign` → 拼成可直开进游戏的直连链接。
- **日常（图像驱动）**：拿直连链接开窗进游戏 → OpenCV 模板匹配点击 → 自动做日常任务。

> 仅用于**本人有权控制**的账号；游戏自动化通常违反用户协议，风险自担。
> 不内嵌厂商密钥、不绕过授权、不做反检测规避。

## 三步直接使用（只下载一个完整绿色包，无需预装 Python）

1. **解压**：把 `ReaDouLuo-green-v1.24.zip`（**精简版，约 20MB**，只发这一个压缩包、不分卷）解压到任意英文短路径目录（如 `D:\ReaDouLuo`；避免中文/空格路径；保持 `客户端/pic` 模板与 `客户端/config.json` 在同级）。包内已内置 Windows 嵌入式 Python 3.12.10 + 预装 pip 26.1.2（含 pip 内置 CA 证书 `pip\_vendor\certifi\cacert.pem`，附 `wheels\pip-*.whl` + `bootstrap_pip.py` 离线兜底）+ **精简关键 wheel 5 个**（`pip`、`cryptography`、`cffi`、`pycparser`、`proxy_tools`，约 5.9MB，保证授权验签与 pywebview 依赖不被网络卡住）+ 源码/文档/93 模板/config/授权模块 + `绿色启动.bat` + `诊断.bat` + `启动控制台.bat`（另附 Windows Inno Setup 安装包制作材料 `packaging/installer.iss`、`packaging/build_installer.bat` 与 `packaging/安装包制作说明.md`）；**不含** playwright/opencv-python/numpy/pywebview/pythonnet 等大件 wheel、任何账号链接/`链接.txt`/`links.example.txt`/`accounts.json`/`accounts.key`、私钥/台账、日志、`.venv`、`open_verify`、`.git`（打包校验含链接/令牌扫描）。只发这一个压缩包（不分卷）。
2. **启动**：双击 `绿色启动.bat`（**关键 wheel 离线安装 cryptography/cffi/pycparser/proxy_tools；playwright、opencv-python、numpy、pywebview/pythonnet 等大依赖首次启动需联网下载（约 100MB），依次从 阿里云镜像 → 清华镜像 → 官方 PyPI（pypi.org）安装**；Chromium 首次约 150MB 也需联网，下载/校验失败且本机有系统 Chrome 时自动改用并默认选中 `channel=chrome`；首次完成后写 `python\.green_ready`，之后日常启动无需再装依赖；失败时窗口直接打印最后一次 pip 错误末尾并提示把 `绿色启动.log` 发客服，诊断详情见 诊断.bat）。完整说明见 docs/14 §1.5 / §26。
3. **使用**：控制台启动后优先打开原生桌面窗口（pywebview + Windows WebView2，无地址栏/标签页/浏览器外框；已有窗口在线时复用，`--no-browser` 仅供调试）；pywebview 或 WebView2 不可用时回退 Chromium/Chrome/Edge `--app` 独立窗口，两者都不可用时给出明确中文提示并退出，**不会改用系统浏览器打开**；每个游戏账号的窗口仍保持各自的独立 Playwright 浏览器窗口不变；到「账号管理」新增/批量粘贴账号或导入旧 `链接.txt`（链接本地加密保存、仅脱敏显示），勾选账号与步骤后可先试运行预览或「运行选中/运行本组」并发运行；付费可选步骤默认不勾选，需在「钻石消费许可」开启并配置上限后确认执行。

- **账号库与多账号并发（v1.7.x 界面）**：`账号管理`页支持新增/编辑/批量粘贴/导入旧 `链接.txt`/删除/分组管理/筛选/搜索/多选/全选本组/运行选中/运行本组/试运行/导出脱敏 JSON；链接以本地密钥加密存 `accounts.json`（页面与导出仅脱敏，不含明文，不进 git/发布包）。`并行运行`页支持并发数（默认 2、上限 6、>4 资源提醒）、每账号独立浏览器窗口/日志/步骤/截图/报告、单账号暂停/继续/停止/关闭窗口/重跑、全部控制、窗口关闭检测与防顶号（同账号/同链接活动任务或保留窗口期间拒绝重复运行）；汇总与报告含账号别名/分组/成功/跳过/失败/钻石消费。详见 docs/14 §10、docs/13 §8.34。
- **中枢拍卖（可选）与钻石消费许可（默认关闭）**：GUI 左栏「步骤清单」新增 5 个付费可选步骤（`中枢拍卖`、`购买挑战次数`、`付费复活`、`购买疲劳`、`付费祈愿`），默认不勾选、灰显并标注「付费项，需设置预算 · 需开启钻石消费许可」；右栏「钻石消费许可」首次开启需中文风险确认，按项目配置上限（拍卖：白名单/单件最高价/单日预算/最多件数；挑战次数：每日次数/最多钻石；复活：每日次数/单次上限；疲劳：每日最多点数；祈愿：每日最多次数），支持「恢复默认（全关）」；dry-run 只列计划与预计总价；真实运行前弹确认窗并核对当前钻石余额，超限写「预算超限」，消费账本汇总到报告与历史。原版依据与未校准项见 docs/13 §8.33、docs/14 §9。
- **看得见的运行 / 手动接管（v1.6）**：
  - 「显示游戏窗口」默认开启：真实运行以 `headless=False` 启动，内容区域窗口 273×519；跑完不自动关闭，控制台「关闭游戏窗口」按钮可随时关闭（直接关浏览器窗口也会被检测）。
  - 「暂停/继续」：点暂停后自动化在当前步骤结束后的步骤边界等待并显示「已暂停（接管中）」，此时可直接在游戏窗口手动点击；点继续后从下一步重新读取界面状态继续，避免与人工操作冲突；暂停中也可直接停止（协作式取消并关闭窗口）。
  - 实时回显：控制台实时显示当前步骤、任务状态、日志与最近一张步骤截图（有头模式同样工作）；详细说明见 docs/14 §1.6。
- **v1.8 新增（已打包）**：账号库（`accounts.json` 本地加密+脱敏+导出不含明文，兼容旧 `链接.txt` 导入、分组管理）、多选/按分组筛选/全选本组/运行选中/运行本组、并发运行（默认 2、上限 6、>4 资源提醒；每账号独立浏览器窗口/日志/步骤/截图/报告；单账号暂停/继续/停止/关闭窗口/重跑；防顶号账号锁与窗口关闭检测）、并行运行页/账号管理页/概览与汇总表按账号分组显示成功/跳过/失败/钻石消费、`中枢拍卖` 等 5 个付费可选步骤与「钻石消费许可」（默认关闭、风险提示、白名单/单价/日预算/件数/次数上限、运行前确认、账本、超限写「预算超限」）、界面排版与等高/徽章溢出修复。详见 docs/14 §9/§10、docs/13 §8.33/§8.34/§8.35。
- **v1.24 修复启动桌面壳阶段长时间无响应/进不去（2026-12-19）**：用户 v1.23 日志显示关键 wheel、阿里云/清华/官方源安装、playwright/opencv/numpy/pywebview/pythonnet 依赖与 Chromium 全部完成并写入就绪标记，最后一行停在「未找到桌面版 exe，使用 Python 启动桌面壳…」，之后无任何报错——原因是（1）`绿色启动.bat` 启动桌面壳时未把桌面壳日志/stdout/stderr 落盘，真实错误看不见；（2）v1.23 开发模式 `dev_mode_status()` 在**每次** `/api/bootstrap`、`/api/license/status` 与启动前都调用 `get_machine_identity()`，Windows 上该函数串行执行多条 PowerShell（每条 timeout 5s）且在首次不可用时降级重试，桌面窗口打开前被阻塞几十秒甚至更久，同时 `get_machine_identity()` 无缓存被前端重复调用，造成「进不去/卡住」；（3）首启联网安装拉到了未验证的最新 `pywebview 6.2.1 / pythonnet 3.2.1 / clr_loader 0.3.1`（`import webview` 不加载 .NET，原生窗口启动时才加载），存在兼容风险。修复：开发模式 `dev_mode_status()` 不再采集机器码（启动/状态接口即时返回）；`get_machine_identity()` 增加进程内缓存、Windows PowerShell 调用加 `CREATE_NO_WINDOW` 防止弹窗；`requirements.txt` 固定 `pywebview==6.2`、`pythonnet==3.0.5`、`clr_loader==0.2.10`（仅 ~0.8MB，不触发 92MB 大依赖重下）；`绿色启动.bat` 就绪标记升级为版本校验 `green ready v1.24`（旧 v1.23 标记自动重新检查并按新 pin 降级小包）、启动桌面壳时设置 `REPLICA_SHELL_LOG=绿色启动.log`、`PYTHONUNBUFFERED=1`、stderr 追加进日志，并检查 `webview/pythonnet/clr_loader` 导入、退出码 0 也记录日志；版本统一 1.24 并重打绿色包；`verify_install_bats.py --green-zip` 新增 marker 版本/桌面壳日志/WebView 导入/policy 不采集机器码/pywebview 固定版本断言；详情见 docs/14 §26、docs/13 §8.55。
- **v1.23 合并开发模式授权开关（2026-12-19）**：合并 `feat/license-dev-switch`（`ad494a2`）并重打绿色包：默认开发模式下**不再要求激活、启动与功能不拦人**，主界面顶部显示「开发模式，授权校验已关闭」（`app.js` 中性横幅 +「查看授权（可选）」入口），`/api/license/status` 返回 `{"status":"dev_mode","ok":true,"status_label":"开发模式，授权校验已关闭",...}`，CLI `license status` 正常退出并显示开发模式、业务命令不被授权拦截；设置环境变量 `REA_DOULUO_LICENSE_ENFORCE=1`（也接受 `true/yes/on`）后恢复原有授权校验行为（未授权/过期/吊销/机器码不匹配等中文提示与拦截、业务入口返回非零、激活错误码校验、`/api/license/status` 恢复 `unlicensed/expired/revoked/machine_mismatch`）；未设置或 `0/false/off/空` 均为开发模式。合并无冲突（`server.py`/`app.js` 自动合并）；版本号统一 1.23 并重打 `ReaDouLuo-green-v1.23.zip`；`verify_install_bats.py --green-zip`（含 policy.py/开发模式标记检查）、`verify_desktop_build.py`、`replica.daily.selfcheck`、`desktop.self_test`、`app_shell.self_test`、`tests/test_license_selfcheck.py`（含新增用例 23/24）全通过；详见 docs/14 §25、docs/13 §8.54。
- **v1.22 修复 v1.21 Ctrl+C 中断后误判成功/继续启动（2026-12-19）**：根因定位——用户 v1.21 `绿色启动.log` 显示关键 wheel 离线安装成功（cryptography/cffi/pycparser/proxy_tools），阿里云源安装 `playwright-1.66.0`（42.7MB，约 50KB/s）下载到 23.6/42.7MB 时用户按 Ctrl+C，pip 以退出码 `-1073741510`（STATUS_CONTROL_C_EXIT）结束，日志出现 `ERROR: Operation cancelled by user`；但 Windows cmd 的 `if [not] errorlevel 1` 只判断 `>=1`，把负退出码当成「成功」，导致脚本跳过清华/官方回退、跳过依赖失败判断，继续写就绪标记并启动不完整环境（日志随后出现 `No module named playwright`/`No module named 'webview'`）。修复：`绿色启动.bat` 全面移除 `if errorlevel` 判断，改用精确退出码比较；`:run_pip` 识别负退出码并返回 130，`:pip_install_deps` 遇到取消立即中止并返回 2，顶层转到新增 `:fail_pip_cancelled`（打印最后错误、提示不要按 Ctrl+C/关闭窗口，不写就绪标记）；所有依赖/Chromium 失败分支清理 `python\.green_ready`；marker 校验改为同时 import `playwright.sync_api.sync_playwright` 防止半成品依赖被当成就绪；联网下载前明确提示约 92MB、窗口可能暂时无实时输出，请不要按 Ctrl+C；诊断新增 `Operation cancelled by user`/`KeyboardInterrupt` 及负退出码/Linux 说明；`verify_install_bats.py` 新增回归断言（禁止 `if [not] errorlevel`、必须识别负退出码并映射取消分支）；版本号统一 1.22 并重打 `ReaDouLuo-green-v1.22.zip`；校验通过（详见 docs/14 §24、docs/13 §8.53）。
- **v1.21 修复 v1.20 启动脚本 pip 缺少 install 子命令（2026-12-19）**：根因定位——用户 v1.20 `绿色启动.log`（中文路径与 `D:\ReaDouLuo` 均复现）显示 4 次 pip 尝试都在约 0.3 秒内以退出码 2 失败，报错均为 `pip/_internal/cli/... Usage: ... python.exe -m pip <command> [options]` + `no such option: --no-index` / `no such option: --find-links`；原因是 v1.20 重写 `绿色启动.bat` 时 4 处 `PIP_ATTEMPT_ARGS` 漏写了 `install` 子命令，实际执行成 `python -m pip --no-index ...`，pip 在参数解析阶段即拒绝，**与网络、镜像、wheel、中文路径、写入权限均无关**。修复：4 处 `PIP_ATTEMPT_ARGS` 全部补上 `install`；离线失败文案改为提示查看日志末尾真实 pip 报错；`诊断` 新增 `no such option` / `Usage:` 命中提示（明确指向脚本参数或 pip 版本兼容问题，不误判网络/代理）；`verify_install_bats.py` 新增回归断言（所有 `PIP_ATTEMPT_ARGS` 赋值必须以 `install ` 开头，且必须存在 `no such option` 诊断提示）；版本号统一 1.21（`server.py`/`index.html`/`app.js`/`desktop.py`/`绿色启动.bat`/`诊断.bat`/`build_green_portable.bat`/`build_installer.bat`/`installer.iss`/制作说明/离线说明/README）并重打 `ReaDouLuo-green-v1.21.zip`（精简 wheel 集合、cacert 保留、日志落盘、末尾报错、代理/SSL/路径诊断均保留）；`verify_install_bats.py --green-zip`、`verify_desktop_build.py`、`replica.daily.selfcheck`、`desktop.self_test`、`app_shell.self_test`、`verify_dist.py --self-test` 全通过；最终包 `ReaDouLuo-green-v1.21.zip` 为 **19,929,033 字节（约 19.0 MiB）/ 697 文件**、sha256 `dbd5364bc983a282c54f60d26ca940a94307469c05bc7587f46cc309d8638d56`（同目录 `ReaDouLuo-green-v1.21.zip.sha256` 一致）；**Windows 实机首次联网安装仍待实测**。详见 docs/14 §23、docs/13 §8.52。
- **v1.20 精简版绿色包（2026-12-19）**：因 v1.19 的 106MB 包体积过大用户无法下载，改为精简版 `ReaDouLuo-green-v1.20.zip`：`wheels/` 只保留 `pip`、`cryptography`、`cffi`、`pycparser`、`proxy_tools` 5 个关键小 wheel（约 5.9MB；`proxy_tools` 在 PyPI 仅有 sdist、保留 wheel 避免首启构建失败）；移除 playwright/opencv-python/numpy/pywebview/pythonnet/greenlet/pyee/clr_loader/bottle/typing_extensions 等大件 wheel，改由首启联网按 **阿里云 → 清华 → 官方 PyPI（pypi.org）** 顺序安装 `requirements.txt`（`--find-links wheels` 兼容本地关键 wheel），关键 wheel 仍优先离线安装；保留 v1.18 修复的 pip `cacert.pem` 处理、每次 pip 尝试日志落盘 `绿色启动.log`、失败时窗口打印最后 20 行错误并提示发客服、代理/SSL/网络/中文路径诊断；`诊断.bat` 改为精简 wheel 清单与 `cryptography/proxy_tools` 离线解析自检；README、`packaging/离线使用说明.txt`、脚本中原「全部依赖离线安装」的说法已同步修正为「关键 wheel 离线 + 大依赖镜像联网安装」；版本号统一 1.20 并重打绿色包；`verify_install_bats.py --green-zip`、`verify_desktop_build.py`、`replica.daily.selfcheck`、`desktop.self_test`、`app_shell.self_test` 全通过；最终包 `ReaDouLuo-green-v1.20.zip` 为 **19,926,019 字节（约 19.0 MiB）/ 697 文件**、sha256 `858a96cc0849caeb499293a46675a8e5ee9a81ec3edff2123f2ca699ff6dd434`（同目录 `.sha256`），单包下发即可；首启需联网下载大依赖约 92MB + Chromium 约 150MB；**Windows 实机首次安装待实测**。详见 docs/14 §22、docs/13 §8.51。
- **v1.19 合并独立桌面窗口修复（2026-12-19）**：合并 `fix/desktop-window-no-browser-fallback`（`d17ff04`）——控制台打开后为独立桌面窗口（pywebview 原生窗口优先；缺 WebView2/原生不可用时回退 Chromium/Chrome/Edge `--app` 独立窗口，无地址栏/标签栏/浏览器外框），两者都不可用时给出明确中文提示并退出，**不再回退系统默认浏览器**；窗口模式收敛为 `auto/desktop/app`（`--desktop` → `desktop`、`--app-shell` → `app`、`REPLICA_CONSOLE_SHELL=browser` 归为 `auto`，无可用窗口时停止本地服务并返回退出码 1；`server.py` 在失败时调用 `desktop.show_error_dialog` 弹窗/输出中文提示），`启动控制台.bat`/`绿色启动.bat`/`desktop_entry.py`/`XiaoRuiRoutine.spec`/`requirements.txt`/`离线使用说明.txt` 同步更新；**每个游戏账号的窗口仍保持各自独立的 Playwright 浏览器窗口不变**（日常执行层未改动）。版本号统一 1.19 并重打 `ReaDouLuo-green-v1.19.zip`（保留 v1.18 内置 15 个 wheel、pip 内置 `cacert.pem` 修复与详细日志诊断；v1.20 起改为精简 wheel + 联网镜像安装，见上）；`verify_install_bats.py --green-zip`、`verify_desktop_build.py`、`replica.daily.selfcheck`、`desktop.self_test`（31 项，含 `--desktop` 与 auto/desktop/app 模式一致性）、`app_shell.self_test`（7 项）全部通过；最终包 `ReaDouLuo-green-v1.19.zip` 为 **111,159,112 字节 / 707 文件**、sha256 `194fe214aab95ef1b13f8dbbdd60d26374d6ee15bb6b100186f1ed00041ae701`（同目录 `.sha256`），单包（约 106 MiB）下发即可；**Windows 实机原生窗口/缺 WebView2 回退/失败提示弹窗仍待实测**。详见 docs/14 §21、docs/13 §8.50。
- **v1.18 内置全量 wheel 绿色包与 v1.17 启动失败根因修复（2026-12-19）**：根因定位——用户 v1.17 `绿色启动.log` 显示离线 cryptography、清华、阿里云、官方四次 pip 均在约 0.7s 内抛 `FileNotFoundError: [Errno 2] No such file or directory`（栈顶 `pip/_internal/cli/index_command.py:50 _create_truststore_ssl_context → ctx.load_verify_locations(certifi.where())`），原因是构建清理规则 `for /r ... (*.pem) do del` 误删了 pip 26.1.2 内置 CA 证书 `python/Lib/site-packages/pip/_vendor/certifi/cacert.pem`（pip wheel 内唯一 `.pem`），与网络/代理/SSL 握手/中文路径/写入权限/缺 wheel 均无关。修复与增强：`wheels/` 预置完整 Windows 离线 wheel 集 15 个（`playwright-1.61.0-py3-none-win_amd64`、`pyee-13.0.0`、`greenlet-3.5.3-cp312-cp312-win_amd64`、`typing_extensions-4.16.0`、`opencv_python-4.13.0.92-cp37-abi3-win_amd64`、`numpy-2.5.3-cp312-cp312-win_amd64`、`cryptography-49.0.0-cp311-abi3-win_amd64`、`cffi-2.0.0-cp312-cp312-win_amd64`、`pycparser-3.0`、`pywebview-6.2`、`pythonnet-3.0.5`、`clr_loader-0.2.10`、`proxy_tools-0.1.0`（新增 `packaging/make_proxy_tools_wheel.py` 由 sdist 打标准纯 Python wheel）、`bottle-0.13.4`、`pip-26.1.2`）；`绿色启动.bat` 首次先 `--no-index --find-links wheels -r requirements.txt` 离线安装（内置全部 wheel），仅失败才依次尝试仅 cryptography 离线兜底→清华→阿里云→官方源（v1.20 已改为精简 wheel + 联网镜像安装，见上）；每次 pip 尝试的 stdout/stderr 写入 `python\.pip_last.log` 并追加进 `绿色启动.log`，失败时窗口直接打印最后一次错误末尾 20 行并提示把 `绿色启动.log` 发客服；自动检测代理环境变量、系统代理（注册表 `ProxyEnable/ProxyServer`）、SSL/证书关键词、wheel 缺失/平台不匹配、写入权限、文件缺失、中文/空格路径并给出对应中文提示（路径含中文/空格明确建议换 `D:\ReaDouLuo`）；`诊断.bat` 新增 `[6]` wheel 目录清单、逐类缺失检查、pip 内置 CA 证书检查与 `pip install --dry-run --ignore-installed --no-index --find-links wheels --only-binary=:all: -r requirements.txt` 离线安装自检，以及路径/代理/系统代理检测；`build_green_portable.bat` 按 pin 下载全部 wheel、清理 `.pem` 时显式排除并断言保留 `cacert.pem`、输出 `ReaDouLuo-green-v1.18.zip`；`verify_install_bats.py` 新增 `pip_cacert_present`、15 wheel 完整性与有效性、随包 pip 离线安装冒烟（覆盖 truststore 回归与移走 cacert 反向复现）、日志/代理/SSL/路径标记校验；最终包 `ReaDouLuo-green-v1.18.zip` 为 **111,153,564 字节 / 707 文件**、sha256 `8522a16386167d45e545bf2909be8090560e173d17847b25fc9a3d766fc6466a`（同目录 `.sha256`），单包（约 106 MiB）下发即可。详见 docs/14 §20、docs/13 §8.49。
- **v1.17 完整绿色包与 Windows 安装包材料（2026-12-19）**：统一版本号 1.17（`server.py`/`index.html`/`app.js`/`desktop.py`/绿色启动.bat/构建脚本/Inno Setup 脚本）；产出 `ReaDouLuo-green-v1.17.zip`（同目录 `.sha256`）含嵌入式 Python 3.12.10、预装 pip 26.1.2、`wheels/pip-*.whl` + `bootstrap_pip.py`、Windows 平台 `wheels/cryptography-49.0.0-cp311-abi3-win_amd64.whl`、`replica/`（含 `licensing/` 与 `data/revocation.bin`）、`客户端/pic` 93 模板与 `config.json`、文档/打包脚本与启动脚本；`绿色启动.bat` 首次初始化优先离线安装 `cryptography`（完整 wheel 集时全部依赖离线安装、否则仅 cryptography 离线后其余走清华/阿里云/官方镜像），并在启动前显式校验 `cryptography` Ed25519 与全部依赖 import；新增 Inno Setup 6 安装包脚本 `packaging/installer.iss`、一键脚本 `packaging/build_installer.bat` 与 `packaging/安装包制作说明.md`（安装到 `Program Files\ReaDouLuo`、开始菜单/桌面快捷方式、卸载项、保留 `%LOCALAPPDATA%\ReaDouLuo` 用户数据，产出 `小瑞日常-1.17-setup.exe`）；`verify_install_bats.py --green-zip`、干净目录解压 `selfcheck`、`/api/bootstrap` 版本与授权接口、禁止文件/私钥/台账/链接/日志与令牌扫描均通过（docs/14 §19、docs/13 §8.48）；**Windows 实机首次初始化与安装包编译/安装/卸载仍待 Windows 实测**。
- **v1.16 授权体系并入主界面（2026-12-19，未打包）**：取入 `replica/licensing/`（Ed25519 离线授权码验签/机器绑定/到期/功能位/吊销列表）、`tools/licensegen.py` 与授权自检；主界面顶部新增授权徽标与中文横幅（未授权/过期/吊销/机器不匹配显示原因 + 本机机器码 +「去激活」，≤15 天提醒续期，剩余 >15 天不打扰），设置弹窗新增第 13 标签「授权」（机器码一键复制、到期日与剩余天数、功能位与最大窗口数、多行授权码自动去空格/连字符与实时 160 字符计数、「激活授权」成功即时更新徽标无需刷新、失败中文提示且不覆盖旧授权）；`server.py`/`cli.py` 启动调用 `build_license_status()` 并在 CLI 出口做授权守卫与 `license machine-code/status/activate` 子命令；`requirements.txt` 增 `cryptography>=41.0`，两个 PyInstaller spec 收集 cryptography 与 `replica/data/revocation.bin`、排除 `tools/`/私钥/台账，绿色启动脚本加入 cryptography 校验与签发端清理；Playwright 四态（未授权/激活成功/错误码/快到期）1440 与 1366 截图 0 溢出 0 console error（`open_verify/ui_license_v16/`，docs/14 §18、docs/13 §8.47），`selfcheck` 与授权自检 22/22 全过，**先不打包 zip**。
- **v1.15 原版界面逐处对齐（2026-12-19，未打包）**：按共享参考帧 K01/K04/K09/K10/K14/K20/K21 量测重做主界面为三栏：左「链接管理 35% + 窗口操作」、中「窗口列表 5 列×6 行 + 运行控制(开始运行/停止/暂停/继续/关闭游戏窗口/演练) + 任务进度 + 深色运行日志 `[HH:MM:SS] message`」、右「日常任务编号复选列表 + 中枢任务 + 更多设置 20.5%」；设置弹窗改为顶部 12 标签竖线分隔/激活紫色下划线、两列密集紫框复选框（勾选浅紫底）、中枢设置含原版 15 档（8+7）中枢拍卖块（一口价/下一场/4~16ms 步进/全部全选/全部全不选/立即执行一次）；移除 2×3 占位网格/彩色标签/页脚；输出同 1280×800 画布原版对比图 `open_verify/ui_ref_v15/compare_home_1280x800.png`、`compare_settings_1280x800.png` 与差异清单（docs/14 §17、docs/13 §8.46）；1280/1366/1440 无横向溢出，selfcheck 全通过，**未打包**。
- **v1.14 原生桌面壳（2026-12-19，未打包）**：新增 `replica/gui/desktop.py`（pywebview 原生窗口：标题「小瑞日常 v1.14」、默认 1280×800、记住位置、可最小化/最大化、关闭窗口停本地服务；启动优先级 原生窗口(Windows WebView2) → Chromium `--app` → 默认浏览器，每级中文日志）；`server.py` 支持 `--desktop`/`--shell auto|desktop|app|browser`（`--app-shell` 保留）；`requirements.txt` 增加 `pywebview>=5.0`；新增 `packaging/XiaoRuiRoutine.spec`（onedir、`小瑞日常.exe`、windowed、收集 webview/WebView2 loader/playwright/客户端模板与静态页）、`packaging/desktop_entry.py`、`packaging/build_desktop.py`、`packaging/verify_desktop_build.py`、`build_desktop.bat`；`启动控制台.bat`/`绿色启动.bat` 优先启动 `小瑞日常.exe`（无则 Python 桌面壳，再否则 app 窗口）；缺 WebView2 给中文安装指引并自动回退。Linux 已验证自检 20 项、三级回退、spec 解析与 PyInstaller Analysis 收集（容器缺 binutils 未产出 Linux 二进制）；**Windows WebView2 原生窗口与 exe 实际构建需 Windows 实机验证**，详见 docs/14 §16、docs/13 §8.45。
- **v1.13 桌面软件观感（2026-12-19，未打包）**：新增 `replica/gui/app_shell.py`，`绿色启动.bat` / `启动控制台.bat` 通过 Chromium/系统 Chrome `--app=http://127.0.0.1:8760/?app=1` 打开独立控制台窗口（无地址栏/标签栏/工具栏，标题「小瑞日常 v1.13」，默认 1280×800 并用 `open_verify/console_window.json` 记住上次位置）；界面改为 42px 图标+小字工具栏（开始/停止/设置/日志/拍卖）、左侧可折叠账号树、2×3 窗口位、固定高紧凑日志（时间+级别+一行；拍卖日志同步含「发送 N 次、成交 N 件、共 N 轮」）、平面单窗口 12 标签设置弹窗（底部恢复默认/取消/保存）；去除「试运行/dry-run/导出 JSON/CSV/API/浏览器/本地服务」等网页感措辞；原版抽帧 `/tmp/vid_frames` 在本环境缺失未能并排原版帧，已提供 v1.12→v1.13 同 1280×800 前后对比与真实 app 窗口截图（`open_verify/ui_desktop_v13/`）；pywebview/PySide6 备选方案记录于 docs/14 §15.4；`selfcheck` 与 `verify_install_bats.py` 全通过。
- **v1.12 精简主界面重做（2026-12-18，未打包）**：主界面只保留三块——顶部细工具栏（账号选择下拉、开始/试运行/停止、拍卖控制台、更多设置、日志目录）、中间 2×3 六格窗口区（占位/实时缩略图）、底部紧凑日志（时间+级别+一行文字）；旧大卡片/汇总卡/统计 chips/右侧栏全部收进默认隐藏的折叠抽屉（从账号选择下拉进入账号管理/步骤/历史截图/任务映射/并行详情/安全）；更多设置改为弹窗，顶部 12 标签（日常/刷怪/背包清理/物品整理/荣誉兑换/中枢/自动换区/物品赠送/自动抽奖/窗口与画面/拍卖许可/钻石许可），紧凑复选框与小输入框，底部恢复默认/取消/保存；绿色仅主按钮与选中态、灰细线极浅绿白底；拍卖控制台保留为独立小窗；`selfcheck` 通过，1440/1366 前后对比截图见 `open_verify/ui_slim_v12/`（docs/14 §14、docs/13 §8.43）。
- **v1.11 拍卖控制台（原版 v2.7.0 规格，2026-12-18，未打包）**：拍卖默认值与规格对齐（提前 1000ms → 计划发送 20:30:59、调用 4~16ms 每轮随机、单件上限默认不限，保留单日最大威望日预算闸）；道具档位支持同名不同价多档（示例 神龙鳞片 5000 / 山龙王头骨残骸 90000 / 神龙鳞片 15000）独立勾选/上限；新增顶部「拍卖控制台」视图：6 窗口默认 2×3（3 列×2 行）平铺、按物理核计算并显示推荐并发（16 核→6，日志头「6 个窗口 × 1 个任务，并发数 6（物理核 16）」）、一键预热全部/一键开始/单窗口停止、逐窗倒计时与发送次数/成交件数/轮次/最近结果/每档统计，日志输出「发送 N 次、成交 N 件、共 N 轮」；演示模式（本地模拟不连游戏/不扣威望）与真实模式（app 窗口只读预热；校准未齐只读待命不盲点）；规格文件 `/workspace/中枢拍卖操作与界面规格/中枢拍卖操作与界面规格.md` 在本沙箱未挂载，按消息要点实现（详见 docs/13 §8.42、docs/14 §13）。截图与指标 `open_verify/ui_auction_v11/`；`selfcheck` 全通过。
- **v1.11 纯净模式黑屏修复（2026-12-18，未打包）**：修复旧纯净模式把 Laya canvas reparent 到 body 并把原父容器 `display:none` 导致 canvas 后备缓冲 0×0 / 纯黑的问题；改为不移动 canvas、保留 canvas 及直系父容器链（`.pure-canvas-host` 铺满视口）、只对兄弟/外壳/浮层做 `visibility:hidden + pointer-events:none`、触发 Laya window resize；新增加载后 3~5 秒画布像素采样黑屏自愈（接近全黑自动退出纯净模式并重载一次、中文日志；手动关闭开关保留）；`pure_view.self_test` 19 项、`selfcheck` 全通过，模拟外壳页 + 真实模板修复前后对比与 app 1x/1.5x/DPR1.5 验证见 `open_verify/ui_pure_fix_v11/`（docs/13 §8.41、docs/14 §11.3）。
- **v1.10 新增（2026-12-18，已打包）**：① 对照原版操作视频逐帧还原「更多设置（原版 9 品类）」标签式卡片：日常设置 / 刷怪设置 / 背包清理 / 物品整理 / 荣誉兑换 / 中枢设置 / 自动换区 / 物品赠送 / 自动抽奖（来源帧号清单与逐项实现进度见 docs/15、docs/13 §8.39/§8.40、docs/14 §12）；② 新增 6 个默认 gated/未校准可选步骤 `hub_boss_reward` / `item_transfer` / `hub_world_boss` / `auto_switch_region` / `item_gift` / `auto_draw`（真实运行返回 `skipped_uncalibrated` 中文原因，不自动交易/赠送/抽奖）；③ 「进入游戏等待时长」已接入真实运行入口等待，20 项背包清理直接驱动既有步骤，其余既有步骤在 dry-run 展示对应设置计划；④ 保存/按页重置写入 `客户端/config.json`（不破坏 `sim`/`task_checked`/未知字段，不含链接/token），API `GET/POST /api/more-settings`、`POST /api/more-settings/reset`、`POST /api/more-settings/action`。
- **v1.9 新增（2026-12-18，历史版本）**：① 游戏窗口改为 Chromium **app 模式**（`--app=<链接>`，无地址栏/标签栏/工具栏，Playwright 直连 app 页面），按屏幕可用区域自动平铺；「更多设置 → 窗口布局」可设宽/高（默认 273×519）、缩放（1.5x/2x）、间距、边距、列数、方向（网格/竖排/横排）、记住上次位置，并支持「应用到当前已打开窗口」「重新平铺」；含 DPR/实测外框校正与 125%/150% Windows 缩放处理；② 中枢拍卖修正为消耗「**威望**」并剥离为独立「拍卖许可（威望）」（总开关默认关闭、道具清单/类别/每件最高威望/优先级/是否重复/单场最大出价次数/4~16ms 间隔、账本与报告按威望记录）；周二/四/六 20:31（20:30:30 预热、提前 1 秒、保护期结束前 1 秒）定时框架、5 秒随机发放结果跟踪、只读探测命令 `python -m replica.daily.auction_probe`（真实道具/威望字段/按钮坐标待活动开启后实机校准，未校准不盲点）；③ **纯净游戏画面模式**（默认开启）：页面注入隐藏全部非游戏外壳（顶部导航/7tu7tu 工具栏/悬浮 smart-button/vsp/广告/客服/二维码/公告外框等），只留 Laya canvas 按 273:519 比例铺满窗口（必要时居中黑边），所有点击/模板匹配按「273×519 逻辑坐标 → 窗口屏幕坐标」换算（1x/1.5x/留边居中），「更多设置 → 游戏画面 · 纯净模式」可关闭用于排查并提供「快捷隐藏悬浮条（即时生效）」。详见 docs/14 §9/§10.6/§11、docs/13 §8.36/§8.37。
- **控制台界面重做（v1.7 起）**：白里透浅绿底（`#F4FAF6` / `#FAFDFB` / `#F1F8F3`，层次靠极轻明度差，绿色仅少量低饱和点缀）；三栏布局：顶部状态条，左侧步骤清单（分组进度 + 总进度条），主区运行控制/实时画面/日志/逐步状态/汇总/历史，右侧当前账号/安全边界/定时/映射；保留开始、试运行、暂停·继续（接管中）、停止、关闭窗口、导出与历史。效果截图见 `open_verify/ui_v17/`（本地验证产物，不入库、不打包）；v1.7 包已按用户确认打包交付。
- **v1.7 功能修复/补充（真实链接复跑）**：修复角色升级 level 误报安全违规、魂环分解 onlyId 精度、斗罗之路硬编码章节、活动页签/武魂/人物/更多九宫格坐标与默认页签偏移、海神九考/斗魂场按钮文案差异、宗门未入宗误报失败；新增摇钱树免费招财、资源找回（活跃值）、每日必做行领取、特训免费特训；默认每日序列调整为 36+5=**41 步**（新增 `money_tree_free` 与 `resource_recover` 解除 gated）；`soultrial` 新增点击挑战后 30 秒状态无变化快速失败（真机 36.07s 返回，不再拖到 420s）。逐条归因、说明书对照审计与真机证据见 docs/13 §8.29。
- 启动/运行失败：双击 `诊断.bat` 生成 `诊断.txt`（系统/Python/venv/依赖/Chromium或Chrome/端口占用；v1.5 起修复了截断问题），连同 `绿色启动.log` 一起排查；绿色版故障见 docs/14 §7.5。

- **更多设置（原版 9 品类）细节（v1.10 已打包）**：对照用户上传的原版操作视频逐帧识别并补齐「更多设置」9 个品类——日常设置 / 刷怪设置 / 背包清理 / 物品整理 / 荣誉兑换 / 中枢设置 / 自动换区 / 物品赠送 / 自动抽奖（含视频来源帧号清单与逐项实现进度表见 [docs/15](docs/15-原版更多设置品类对照.md)、[docs/13](docs/13-全功能复刻覆盖表.md) §8.39、[docs/14](docs/14-最终使用文档.md) §12）。控制台「更多设置」页顶部新增标签式卡片（保存/按页重置/全选/未校准动作中文拦截）；新增 6 个默认 gated/未校准的可选步骤（`hub_boss_reward`/`item_transfer`/`hub_world_boss`/`auto_switch_region`/`item_gift`/`auto_draw`），进入游戏等待已接入真实运行，20 项背包清理直接驱动既有步骤；未校准项不自动交易/赠送/抽奖。已并入 v1.10 单一完整绿色包（见下）。详见 docs/15。
- **交付校验**（只发一个完整绿色包，位于 `/workspace` 根目录，同名 `.sha256` 文件；**不再生成分卷/合并脚本**）：
  - `ReaDouLuo-green-v1.10.zip`：**15,671,967 字节 / 677 文件（含 93 个模板）**；sha256 `caa6b819fe2c386146619252d615fb5478d8e5e31b0b1b64aaaef7f6136b3957`（与同目录 `.sha256` 一致；包内文档为避免哈希自引用写以同目录 `.sha256` 与仓库 docs/13 §8.40 为准）。内含 Windows 嵌入式 Python 3.12.10 + 预装 pip 26.1.2 + `wheels/pip-26.1.2-py3-none-any.whl` + `bootstrap_pip.py` + 源码/文档/93 模板/config + `绿色启动.bat`（v1.10 标识）+ `诊断.bat`；不含任何链接文件/账号库/日志/验证产物（`verify_install_bats.py --green-zip` 与干净目录 `selfcheck` 全部通过）。
  - v1.9 历史包（不再交付）：15,634,536 字节 / 675 文件，sha256 `8dbd01d2a0680b7911a14c5c6b7028eb1fa847d53a4cac7d3adb08ce4c128250`；当前下载统一为 v1.10。
- **模板恢复说明**：沙箱重建丢失 gitignored 的 `客户端/` 后，已由附件恢复 90 个真实模板 + `config.json`（sha256 `1c6185f3…bc34`）并补齐 93 个模板（`奖励弹窗X`/`邮件图标`/`资源找回` 为现有真实模板派生的替代图，详见 docs/14 §1.5）；`selfcheck` 全部通过。
- **Windows 实机未验证提示**：v1.6 起的有头窗口/暂停接管/自动开浏览器逻辑已通过 Linux 桩验证、前端 DOM 交互测试与 `DISPLAY=:99` 有头 Chromium 实测（273×519 截图/关窗），但 Windows 实机上运行 `绿色启动.bat`、`install.bat`、`诊断.bat` 仍待首次实测确认（详见 docs/14 §1.6 / §1.5）。

> Linux/命令行等价：`pip install -r requirements.txt && python -m playwright install chromium && python -m replica.gui`。
> 详见 [docs/14](docs/14-最终使用文档.md) §0「直接使用（完整绿色包）」、§1.5 安装链路/诊断/绿色版、§1.6 看得见的运行与手动接管与 §1.2。

## 快速开始（仓库源码 / 开发与 Linux 用法）

普通用户直接按上方三步使用 `ReaDouLuo-green-v1.24.zip` 即可（内置嵌入式 Python + 关键 wheel，大依赖首启联网走阿里云/清华/官方 PyPI 镜像安装，无需预装任何环境）。
以下是仓库源码/Linux 开发用法：Windows 源码环境可双击包内 `install.bat`（建 `.venv` + 装 `requirements.txt` + 下载 Chromium），
在 `链接.txt` 填好链接后双击 `run.bat` 跑完整 35+5=40 步日常（详见 [docs/14](docs/14-最终使用文档.md) §1.1）；
或双击 `启动控制台.bat` / 运行 `.venv\Scripts\python.exe -m replica.gui` 打开本地桌面控制台（原生窗口优先，不打开系统浏览器；详见 docs/14 §0 / §1.2 / §1.3）。
无人值守定时可运行 `packaging\create_scheduled_task.bat`（schtasks 注册每日任务，调用 `run_scheduled.bat`，跑完写日志与汇总）。

Linux：

```bash
pip install -r requirements.txt
python -m playwright install chromium
python -m replica.gui                              # 本地桌面控制台（默认原生窗口，不可用时独立窗口，不回退浏览器）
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
默认序列已扩展为 **36+5=41 步**（在斗魂场/杀戮之都/学院试炼/海神九考/魂环分解基础上，新增 `money_tree_free` 摇钱树免费招财，并将 `resource_recover` 资源找回解除 gated 接入默认序列；含时间窗口、次数门禁、结算等待上限、顶号恢复与失败隔离）。功能审计口径请以 docs/13 §8.29.2 的本轮真机诚实计数为准。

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
