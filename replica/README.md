# 上号器复刻（浏览器驱动版）

复刻「小璃上号器」的核心功能：**登录平台 → 抓 token/time/sign → 生成直连链接**。
采用 **Playwright 打开平台真实登录页** 的方式，从页面自身流量里取凭据。

> 与厂商原工具的区别：不内嵌任何厂商硬编码密钥（sign 盐 / AES key / RSA），
> 不做纯协议「秒登」，也不做指纹仿冒规避。因此更慢（要开浏览器），但更干净。

## 安装

```
pip install playwright
python -m playwright install chromium
```

## 用法

```
# 关闭无头便于人工观察/填验证码
python -m replica.cli xingyuyx 你的账号 你的密码 --small 1 --type 7tu7tu
```

- `platform`：见 `replica/platforms.py`（当前 xingyuyx、4399 为骨架配置）
- `--small`：进第几个小号（从 1 开始）
- `--type`：直连类型 `z7xz / 7tu7tu / 50pk / yihao`
- `--headless`：无头运行

输出会打印抓到的 token/time/sign 与拼好的直连链接。

### 直接开链接（你的常用方式）

```
python -m replica.cli open "https://7tu7tu.com/dldl?gid=1002997&pid=16&token=..." --keep
python -m replica.cli open --file links.txt --keep   # 每行一条，批量开窗
```
默认 273×519 视口；`--keep` 保留窗口；`--headless` 无头。链接即凭据，勿外传。

### 日常（图像匹配点击）

```
python -m replica.cli daily "<链接>" --shot shot.png          # 截图校准
python -m replica.cli daily "<链接>" --click "点击返回,@30,402,进入游戏" --keep
python -m replica.cli daily "<链接>" --keep                    # 默认流程
```
模板来自 `客户端/pic`（95 张）。进入主界面后的具体任务按钮需按实测截图校准，详见 docs/10。

## 状态 / 待校准

| 部分 | 状态 |
|------|------|
| `links.py` 直连拼接 | 依据说明书+常量，**待真实凭据实测**校准参数（是否带 time/sign/pid） |
| `platforms.py` 登录页 URL/默认参数 | 21 平台目录 + 8 个可驱动配置（xingyuyx 较准，其余待校准）；选择器为通用启发式 |
| `browser_capture.py` 抓取 | 骨架可用；各平台 token 出处不同（URL/Cookie/localStorage），需逐平台验证 |

## 扩展平台

在 `platforms.py` 增加一项：登录页 URL、默认 gid/ag、四个选择器（账号/密码/协议/登录、进游戏）、token 参数名、推荐直连类型即可。

## 合规

- 仅用于**你本人有权控制**的账号。
- 游戏自动化通常违反平台/游戏用户协议，风险自担。
- 本工具不绕过厂商授权/许可，不含厂商密钥，不做反检测规避。
- 抓到的 token/链接是登录凭据，勿外传。