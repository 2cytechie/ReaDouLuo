# 02 · 斗罗大陆 H5 登录与 API 协议文档（实证版）

> 来源：解密 `login_manager.pye` / `capture_worker.pye` 后，从字节码常量与反汇编还原。均为客户端**自身实现**，用于互操作/自有账号自动化。含硬编码密钥与签名盐，**仅限本地，切勿外传或公开**。
> 标记：✅ 已还原　🟡 部分还原（需补）　⏳ 待验证（需自有账号实测）

## 1. 登录总模型

两种方式：
1. **浏览器型**：Playwright 打开平台登录页 → 填账号密码 → 勾协议 → 登录 → 选小号 → 进游戏 → 从页面/Cookie 取 `token`，加上 `time`、`sign`。
2. **协议型（纯 HTTP，推荐复刻）**：直接调平台 SDK 接口换取 token（7li、熊猫、4399 部分、28-昊天 等），不开浏览器。

抓到的凭据统一产出三元组 **`token / time / sign`**（部分平台另有 `gid / pid`），再拼成「直连链接」打开游戏。

## 2. 直连链接模板（加速器/官方直连）

| 类型 | 模板 | 说明 |
|------|------|------|
| T1 z7xz 官方 | `https://app.xxh5.z7xz.com/login.php?gid={gid}&...&token={token}` | 手机端直连 |
| T2 7tu7tu | `https://7tu7tu.com/dldl?...` | 通用加速器（默认） |
| T3 50pk | `https://dldl.50pk.com/login.php?gid={gid}&pid={pid}&token={token}` | 50pk |
| T4 伊号 | `http://www.yihao8888.com/login.php?...` | 伊号 |
| T5-7 | 新玩 / 猪猪游 / 小童话 加速器 | 各自域名 |

> 具体拼接参数（是否带 `time`/`sign`/`pid`）随加速器不同，T3 已确认是 `gid & pid & token`；其余见 `login_manager.dis.txt` 中对应模板函数。

## 3. 平台登录/换票接口一览（✅ 已提取）

| 平台 | 关键接口 | 换票/凭据 | 备注 |
|------|----------|-----------|------|
| **4399** | `h.api.4399.com/intermodal/user/login`、`/intermodal/user/grant2`、`/intermodal/game/url`、`/g.php?gameId=` | Cookie `4399_HTML5_ACCESS_TOKEN` | `proto_4399_token(account,password,proxy)` |
| **37 / 37wan** | `pvt-api.37.com.cn/h5verify/ptoken`（ptoken 校验，JSON/JSONP）→ `m-api.37.com.cn/h5sdk/active` | 返回 `token/time/sign` | `_37_get_sign(params)` + `cryptojs_aes_encrypt` |
| **7li 七里** | `GET gameapi.7li.cn/h5/getSignConfig`（取 nonce）→ `POST gameapi.7li.cn/h5/login`；`/zfapp/login` | BASE64 长 token，含 `{token,time,sign}` | **纯协议**，见 §4 |
| **熊猫** | 纯协议登录 | BASE64 长 token | 「熊猫协议登录成功」 |
| **畅玩 xingyuyx** | 登录页 `h5.xingyuyx.com/h5/login/index?gid=&ag=`；`hjy.xingyuyx.com/SdkLogin/issue/platformSdkLogin`、`/h5issue/issue/init` | iframe `u_token` | 需勾协议 |
| **猪猪游 zhuzyou** | `game.zhuzyou.com/gameapi/h5/login`；`hjy.zhuzyou.com/SdkLogin/issue/platformSdkLogin`；`m.zhuzyou.com/sdk.php/game?game_id=&agent_id=&token=` | 登录成功 `mem_id` | iframe `speed.zhuzyou.com/h5games/public/...` |
| **会游 huiyou** | `game.huiyouyx.com/#/play/1/{..}`；`gameapi.huiyouyx.com` | 登录成功 `userId` | 协议分流 |
| **小叮当 xiaodingd** | `page.xiaodingd.cn/active/h5Iframe?url=`；`m.xiaodingd.cn/sdk.php/game?game_id=&agent_id=&q_id=` | iframe / u_token | |
| **xmshouyou** | `hjy.xmshouyou.xin/SdkLogin/issue/platformSdkLogin`；`m.xmshouyou.xin/sdk.php/game?game_id=&agent_id=` | JWT | |
| **cdqcwl(七创/QC)** | `h5issue-game.cdqcwl(.2).com/v1/issue/platformSdkLogin`、`/v4/issue/init`；`h5sdk.cdqcwl(.2).com` | JWT → u_token | **RSA 签名**，见 §5 |
| **28-昊天服** | 28折登录 → 小号列表 → 600uu `initApi/loginApi` → 600uu login → `ggxx gameHomeUrl` → 37 入口 | `{link, token, time, sign}` | `applyapi.600uu.com/h5game/newshangjing/login`、`applyapi.ggxx.net/h5game/...` |
| **37.com.cn 系** | `37.com.cn/h5game/public/?pid=&gid=` | | |
| 其他 | etuw(`game.etuw.cn/#/h5/1/`)、tao648、tian-xsy、zaomeng、5144wan、kkwanyx、cheinapp、jzsyvip、hlygames、zjdzb | | 多为 `#/h5/{pid}/{gid}` 路由 |

> 全量 URL（122 条）见 `tools/pye_decoded/*.consts.txt`。

## 4. 七里(7li) 协议登录 + 签名（✅ 完整还原）

```python
# ① 取 nonce
cfg   = GET https://gameapi.7li.cn/h5/getSignConfig  ->  cfg.json()["data"]["nonce"]
# ② 构造 payload
payload = {
  "channelId": channel_id,          # 平台配置里的渠道 id
  "device":    "H5",
  "gameId":    game_id,
  "userName":  account,
  "password":  qili_aes_encrypt(password),   # AES-128-CBC+ZeroPadding+Base64，见 §6
  "nonce":     nonce,
  "appId":     "GAME_APP_H5_V_1",   # _QILI_APP_ID
  "time":      int(time.time()*1000),
  "udid":      md5(f"qili-udid-{account}").hexdigest(),
}
# ③ 签名：key 升序 → "k=v&" 拼接 → 尾部接 SECRET → md5
raw  = "".join(f"{k}={payload[k]}&" for k in sorted(payload))
sign = md5((raw + _QILI_SIGN_SECRET).encode("utf-8")).hexdigest()
# ④ 登录 → 返回 BASE64 长 token（含 token/time/sign）
POST https://gameapi.7li.cn/h5/login   (payload + sign)
```
- `_QILI_SIGN_SECRET` = `galypvr6efkme13pddswtk6yef1d24cwm41jvempu6ih`（敏感）
- `_QILI_APP_ID` = `GAME_APP_H5_V_1`

## 5. CDQCWL / QC 的 platformSdkLogin 签名（✅ 已还原算法，⏳ 待实测）

docstring 原文流程：
1. key 按字母序重排（等价 JS `Object.keys().sort()`）
2. `S(o) = encodeURIComponent(k)=encodeURIComponent(v)`，用 `&` 连接（**querystring，不是 JSON**）
3. 按 UTF-8 **每 53 字节**切段（RSA-512 明文上限≈53），**PKCS#1 v1.5 逐段 RSA 加密**
4. 各段密文转 hex 串接，不足 128 hex 位左补 0
5. **自定义 3-hex → 2-b64** 编码输出（非标准 base64，末尾按 4 倍数补 `=`）

- RSA 公钥 `_QC_RSA_PUB_B64 = MFwwDQYJKoZIhvcNAQEBBQADSwAwSAJBAJoSTxp3DN2fMKRZrPaUro4pFCkCoQpUv0fKqc0/dyn3tkZLA53g8hdyi7DSwhoeq53SAeD2sNbgfTtuFrjdsRsCAwEAAQ==`
- `_QC_APP_ID = 1104891991e765c8436e9fd818e5b660`
- `_QC_EXT_INFO_JSON` = 见 consts（`sdk_platform: qiliyouxi1, game_id: 2598, ...`）
- 接口：`/v4/issue/init` 与 `/v1/issue/platformSdkLogin` 共用此 sign

## 6. 账号/密码加密（✅）

| 用途 | 算法 | Key = IV |
|------|------|----------|
| 七里密码 | AES-128-CBC + ZeroPadding + Base64 | `_QILI_AES_KEY` = `jU7hu4tgw99Hj80t` |
| 猪猪游密码 | 同上 | `_ZZY_AES_KEY` = `3wmcm39egcz3eez5` |
| 会游 / V26 | 同上 | `_HY_AES_KEY` = `jU7hu4tgw99Hj80t`、`_V26_AES_KEY` = `jU7hu4tgw99Hj80t` |
| 37 | CryptoJS AES（`cryptojs_aes_encrypt`） | 见 consts |

> 与前端 `CryptoJS.AES.encrypt + CryptoJS.pad.ZeroPadding` 输出逐字节一致。

## 7. token 提取（capture_worker，✅ 手法）

- Cookie：`4399_HTML5_ACCESS_TOKEN`
- iframe/URL 正则：`h5sdk\.cdqcwl2\.com/sdk/[^"\']*?u_token=([A-Za-z0-9%+/=_\-]+)`
- 页面解析 `u_token`；`g_token`；`candidate_token`；BASE64 长 token 判定；「37 返回空 token/sign」等失败分支。
- ⚠️ worker 内含**伪装 iPhone Safari、隐藏 `navigator.webdriver`** 的指纹注入脚本（反检测）。**本文档记录其存在，不复制具体规避实现**。

## 8. 工具自身授权后端（✅，与游戏无关）

`backend.appmiaoda.com/projects/supabase338130544682381312/functions/v1/`
→ `verify-account`、`verify-sync`、`notifications`（妙搭/Supabase Edge Functions）。
这是「小璃」作者的账号授权/同步服务，**不在复刻目标内**，仅作说明。

## 9. 数据字典（延续，✅ 来自 config.json）

世界BOSS id `20301-20308/20401-20408/20501-20503`；祈愿箱 `135001→502 …`；魂兽年限；43 项日常；背包清理 20 项；平台分组 44 类。详见 [01](01-客户端架构与保护机制.md) §5。

## 10. 下一步验证清单

- [ ] 用自有账号实测 7li 协议登录，比对 sign 是否通过。
- [ ] 补全 4399/37/熊猫/28-昊天 的请求字段与响应结构。
- [ ] 抓包核验各加速器的直连链接真实参数。
- [ ] 解包「小璃日常.exe」，定位 `_daily_boot` 的 AES-GCM 密钥与日常任务逻辑。