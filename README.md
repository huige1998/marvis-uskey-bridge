# marvis-uskey-bridge

腾讯 Marvis（yybadaccess.3g.qq.com）uskey 本机签名桥：让 magpie-providers-hub
插件的 `hub-marvis` 渠道在 2026-11-18 上游 uskey 门禁之后继续可用。

> 上游门禁：`/v1/chat/completions` 校验 `Ual-Access-MarvisExt` 里的 uskey 必须
> 按本次请求上下文（bus_info 七字段）由 QIMEI 算法现签，随机串一律
> `4100404 客户端通用错误:请求被风控拦截`。插件原版只能发随机 uskey（作者注释
> 明说没有 beacon DLL 就是死路），本仓库用开源逆向算法在宿主机上现签补上。

## 组成

| 文件 | 作用 |
|---|---|
| `uskey_signer.py` | HTTP 签名服务（宿主机常驻，POST /sign 现签 uskey） |
| `marvis_patch.py` | 对插件 `src/marvis.mjs` 打补丁（随机 uskey → 签名桥现签） |
| `probe_models.py` | 模型槽位探测（哪些 model 名真的能用、上游真实路由） |
| `query_wallet.py` | 令牌钱包查询（账号级共享额度） |

## 算法出处

- **uskey 算法**：MiraiHub 仓库 PR #55 的 `uskey_local.py`（纯 Python）。
  `uskey = custom_b64(header24 ‖ AES-128-CBC(K_AES, IV=K_AES, TEA 双反馈流))`，
  产物 504 字符 / 376 字节 / 前缀恒 `CsDVDCER`。
  TLV 320 字节结构：`md5(bus_info)@67`、qimei36 两处@47/@152、毫秒@95、
  周计数 JSON@248（固定 113 字节）、TLV 总长声明@0。
- **bus_info 七字段固定顺序**：`marvisAgentTag & marvisConversationID &
  marvisResponseID & marvisScene & model & nonce & originOpenID`，
  与请求头 `Marvis-*` 一字不差（md5(bus_info) 在 TLV @67，错一个字符全废）。
- **qimei36**：36 位设备指纹，从本机腾讯 Beacon 数据库
  `%APPDATA%/Tencent/beacon/bc_*.db` 明文 JSON 里挖（`"qimei36":"..."`）。

## 部署步骤（ECS + docker 部署的喜鹊/Magpie）

```bash
# 0. 依赖：MiraiHub PR55 算法包放到 /root/uskey-algo（admin/platform/marvis/core/uskey_local.py）

# 1. 签名服务常驻（systemd transient；nohup+ssh 后台会被会话退出杀掉）
systemd-run --unit=uskey-signer --property=Restart=always \
  --property=Environment="USKEY_QIMEI=<你的qimei36>" \
  --property=Environment="USKEY_ALGO_DIR=/root/uskey-algo" \
  /usr/bin/python3 /root/uskey_signer.py
curl -s http://127.0.0.1:18618/health   # {"ok": true, ...}

# 2. 打补丁
docker cp magpie:/config/magpie/plugins/node_modules/magpie-providers-hub/src/marvis.mjs /root/marvis_host.mjs
USKEY_SIGNER_URL=http://172.17.0.1:18618 python3 marvis_patch.py
node --check /root/marvis_host.mjs
docker cp /root/marvis_host.mjs magpie:/config/magpie/plugins/node_modules/magpie-providers-hub/src/marvis.mjs
docker restart magpie

# 3. 账号：hub 插件要求 plugin-auth.json 的 hub-marvis 键满足
#    acctOf 认外层 {openid, access/accessToken, guid, loginType}
#    authOfChannel 认 auth.channel === 'marvis'
#    （从别的已登录 marvis 渠道克隆账号 + 加 channel 字段即可）

# 4. 验证
docker exec magpie magpie provider test hub-marvis
journalctl -u uskey-signer | grep SIGN
```

实测：`✓ chat 1111-1376 ms · DeepSeek V4.1 Flash`，三模型全通。

## 可用模型（普通个人账号实测）

| 请求 model | 上游真实路由 | 备注 |
|---|---|---|
| `deepseek-v4-pro-external` | deepseek-v4-1-flash-261017 | 主力，工具+视觉 |
| `hy3` | **hy4-flash** | 槽位名三代，真身四代 flash |
| `HY-Vision-2.0-instruct` | 自身 | 视觉理解（看图/OCR），非生视频 |
| `gpt-5.4-*` / `claude-*` | ❌ 4130001 无效模型id | 套餐未授权，槽位按账号/套餐下发 |

额度为账号级令牌池（个人号 1000 万），所有模型一起扣。

## 已知坑（都是踩过的，别再踩）

1. **测错对象**：`magpie provider test marvis` 是另一个插件
   （@jixing475/magpie-marvis，随机 uskey 死路）；本补丁对应渠道是
   **hub-marvis**。报错文案会骗人，先对渠道名。
2. **model 必须动态签名**：body 里的 model 要进 bus_info 一起签，
   硬编码 deepseek 然后发 hy3 必 4100404。
3. **钱包签名**：nonce 必须 4 位数字、Content-Type 带 charset，否则 403。
4. **withUskeyLock 并发锁**在 magpie 打包环境报 not a function，勿用。
5. **18617 端口**常被 agentrouter_forward_proxy 占，签名器用 18618。
6. **插件升级会覆盖补丁**，重跑 `marvis_patch.py` 即可（补丁器幂等）。
7. 本机 Beaocn db 挖 qimei36：客户端卸载后 Prefetch/MuiCache/`.marvis`
   junction/beacon db 明文 JSON 都可能残留。

## 免责

本项目仅供学习与个人已授权账号的自用研究，不得用于商业用途或他人账号。
上游协议随时可能变更，本仓库不保证持续可用。
