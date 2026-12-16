# 07 · 「小璃日常」AES-GCM 保护机制

> 目标程序：`D:/斗罗大陆/客户端/小璃日常.exe`。结论：**Nuitka 编译 + `core.pak`（AES-GCM 加密模块包）+ 原生 guard（Cython）供密钥**。本文记录已实证的机制；**最终 AES 主密钥尚未取出**（藏在 Cython 原生代码，见 §5）。

## 1. 打包形态（与上号器不同）

| 项 | 上号器 | 日常 |
|----|--------|------|
| 打包 | PyInstaller onefile | **Nuitka**（无 cookie/PYZ；区段 `.text` 56MB + `.rdata`/`.pdata`/`.xdata`/`.eh_fram`，内嵌 "Nuitka" 串） |
| 模块保护 | `.pye` = PYE1 + XOR + marshal | **`core.pak` = AES-GCM 加密模块包** |
| 引导 | `_bootstrap`（明文 PYZ 模块） | `_daily_boot.py`（Nuitka 编译）+ `_guard.pyd` |

因为 Nuitka 把 Python 编译成 C，**没有 `.pyc` 可反编译**；但业务逻辑仍以「AES-GCM 加密的 marshal 字节码」形式放在 `core.pak`，运行时解密后 `marshal.loads` + `exec`。所以只要拿到 AES 密钥，`core.pak` 里的模块就能还原成可反汇编的字节码（沿用 [05](05-解包分析实录.md) 的 xdis 流程）。

## 2. `core.pak`

- 位置 `客户端/core.pak`，1,108,058 字节，**熵 7.999**（全加密），无明文模块名/无 zip/7z 头。
- 由 `_daily_boot` 的 `_PakFinder`（`importlib.abc.MetaPathFinder` + `Loader`）提供模块；`_PAK_NAME` 即 `core.pak`。

## 3. 加载/解密流程（`install()`，从 `daily_loader` 常量链还原）

```
seal = _guard.unlock()                        # ← 返回 sealed 对象，含主密钥
# 对某个模块条目：
plain = AES.new(key, MODE_GCM, nonce=nonce).decrypt_and_verify(ct, tag)   # 校验 MAC，失败→"程序文件校验失败"
code  = marshal.loads(zlib.decompress(plain))                             # 还有 zlib 解压
mods[...] = code
meta_path.insert(_PakFinder(modules=mods, ...))   # 注册后 import 即命中
main.main()
```

- 参与的名字：`_guard.unlock / seal.key / nonce / tag / ct / comp / mods / hashlib.sha256.digest / AES / MODE_GCM`。
- `crash.log` 里的 `Crypto...AESGCM.decrypt_and_verify → MAC check failed → 程序文件校验失败` 正是这一步（`core.pak` 被改/密钥不对）。

## 4. 密钥来源：`_guard.pyd`

- `_guard.pyd`（781,824B）导出 `PyInit__guard`，是「embed v2」外壳：把内嵌的 `_guard_impl.pyd` 写到临时目录再 `LoadLibrary`，并在 Python 层注入一段明文引导脚本 `# _guard_boot.py`（做**窗口同步修复**、给 `DailyBotWindow/DouroBotWindow` 打补丁、往 `DAILY_TASKS` 插 `kfboss` 任务）。
- **已切出内嵌 impl**：在 `_guard.pyd` 偏移 **652016** 处有一个合法 PE，已保存为 `tools/_guard_impl_carved.pyd`（91,136B，导出 `PyInit__guard`）。
- 该 impl 是 **Cython 编译**（字符串 `_secure_stage/_guard.pyx`），暴露：`unlock / arm / trip / revoked / licensed / checkpoint / _assemble / _dbg / _bad_proc`，并引用 `python312.dll`。
- 结论：**AES 主密钥由 `_guard.unlock()` 提供**，实现为 Cython 原生代码（非字节码，无法直接反汇编成 Python）。

## 5. 现状：机制清楚，密钥未取出

- 已确认：`core.pak` 是 AES-GCM（`MODE_GCM` + 每模块 `nonce`/`tag`）加密的 `zlib(marshal 字节码)`；密钥 = `_guard.unlock().key`（或等价）。
- **未取得最终 AES key**：它不在明文常量里，需要二选一：
  - **(A) 静态深挖** `_guard_impl_carved.pyd` 的 Cython 机器码（Ghidra/IDA，定位 `unlock` 里 key 的来源：硬编码/派生/从 exe 或 machine 计算）。耗时但**零风险**。
  - **(B) 动态 dump**：在**你本人机器**正常启动 `日常.exe`，用非侵入方式在 `decrypt_and_verify` 后 dump 明文 / 或直接 dump 解密后的 `mods`，再反汇编。最快，但见风险。

## 6. ⚠️ 风险提示（务必先读）

`_guard` 带 `arm / trip / revoked / _bad_proc / _dbg / checkpoint` —— 这是**反调试/反篡改自毁**逻辑。如果在调试器/Frida/异进程里调用 `unlock`，很可能触发 `trip` → 标记 `revoked`，**有导致你这条 2027-01-15 授权被吊销/失效的真实风险**。因此：
- **不建议**在我这边（无显示、非原环境）直接 `import _guard; unlock()`。
- 动态方案应仅在**你自己的机器、正常启动原程序**的前提下、用尽量非侵入的方式（例如只在进程内 dump 解密结果，不改文件、不挂调试器触发点）进行。

> 本文到此为止**没有**执行其 guard、**没有**尝试绕过授权；只做机制分析与安全切分。