#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
marvis.mjs 补丁器 —— 把 magpie-providers-hub 的 marvis 渠道从「随机 uskey」
改成「本机签名桥现签 uskey」
==============================================================

对插件文件 src/marvis.mjs（先 docker cp 出来）打以下补丁：

  1. 注入 USKEY 签名块：buildIdentity / signUskey / marvisExtReal /
     marvisExtRealSync（调宿主机签名器 HTTP 服务现签）
  2. llmHeaders 改 async，Marvis-Conversation-ID / Marvis-Response-ID 用真值
     （与 bus_info 一字不差，md5(bus_info) 在 TLV 里）
  3. chat() 构造 headers 改 await 现签，**model 按请求体动态传参**
     （模型名必须进 bus_info 一起签，硬编码必 4100404）
  4. CLIENT_VERSION 对齐真客户端版本

用法（在装了 magpie 容器的宿主机上跑）：
  docker cp magpie:/config/magpie/plugins/node_modules/magpie-providers-hub/src/marvis.mjs /root/marvis_host.mjs
  USKEY_SIGNER_URL=http://172.17.0.1:18618 python3 marvis_patch.py
  node --check /root/marvis_host.mjs          # 语法自检
  docker cp /root/marvis_host.mjs magpie:/config/magpie/plugins/node_modules/magpie-providers-hub/src/marvis.mjs
  docker restart magpie

环境变量：
  USKEY_SIGNER_URL  签名器地址（容器视角），默认 http://172.17.0.1:18618
  MARVIS_SRC        补丁目标文件，默认 /root/marvis_host.mjs

验证：
  docker exec magpie magpie provider test hub-marvis
  journalctl -u uskey-signer | grep SIGN      # 签名器应有命中

已知坑：
  · withUskeyLock 并发互斥锁在 magpie 打包环境报 not a function，勿用；
    并发串包风险暂接受（单用户场景撞不上）
  · magpie 插件运行时（bun）与 node_modules 是同一文件（硬链接），补丁一份即生效
  · 重启后原版可能被插件升级覆盖，重跑本补丁器即可
"""
import os
import re
import sys

SRC = os.environ.get('MARVIS_SRC', '/root/marvis_host.mjs')
SIGNER = os.environ.get('USKEY_SIGNER_URL', 'http://172.17.0.1:18618')

data = open(SRC, encoding='utf-8').read()
backup = SRC + '.bak-uskey'
if not os.path.exists(backup):
    open(backup, 'w', encoding='utf-8').write(data)
    print('[backup] ->', backup)
else:
    print('[backup] 已存在，保留最初原版')

# ---------- 补丁块：USKEY 签名三件套 ----------
NEW_MARVIS_EXT = r"""
// ── 真签 uskey（MiraiHub PR #55 算法，本机 HTTP 签名桥）──────────────────
//
// 上游 2026-11-18 起 uskey 门禁：uskey 必须按本次请求的 bus_info 由 QIMEI
// 算法现签（自定义 base64 + AES-128-CBC + TEA 双反馈，504 字符/376 字节/
// 前缀 CsDVDCER）。随机串必 4100404。
// 签名器：宿主机 HTTP 服务（见仓库 uskey_signer.py）
//   入参 {agentTag, conversationId, responseId, scene, model, nonce, openid}
//   回参 {uskey, qimei36}
// bus_info 七字段固定顺序，与 Marvis-* 头一字不差 —— md5(bus_info) 在 TLV 里，
// 错一个字符整块作废。**model 必须随请求体动态传入**，硬编码必拦。

const USKEY_SIGNER = process.env.MARVIS_USKEY_SIGNER || '{SIGNER}'

const USKEY_STATE = {
  convId: '',
  respId: '',
  nonce: '',
  uskey: '',
  qimei36: '',
  guid: '',
  mintedAt: 0,
}

function hex32() {
  return randomUUID().replace(/-/g, '')
}

/** 本请求身份三元组 + bus_info（七字段固定顺序） */
function buildIdentity(acct, model = 'deepseek-v4-pro-external') {
  const conversationId = `conv_${hex32()}`
  const responseId = randomUUID()
  const nonce = randomUUID()
  const busInfo = [
    `marvisAgentTag=auto_discovery`,
    `marvisConversationID=${conversationId}`,
    `marvisResponseID=${responseId}`,
    `marvisScene=${SCENE}`,
    `model=${model}`,
    `nonce=${nonce}`,
    `originOpenID=${acct?.openid ?? ''}`,
  ].join('&')
  return { conversationId, responseId, nonce, busInfo }
}

/** 调签名器现签一块 uskey。失败抛错（让上游 503，别拿随机串去污染号）。 */
async function signUskey(acct, model = 'deepseek-v4-pro-external') {
  const id = buildIdentity(acct, model)
  const res = await fetch(`${USKEY_SIGNER}/sign`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      agentTag: 'auto_discovery',
      conversationId: id.conversationId,
      responseId: id.responseId,
      scene: SCENE,
      model,
      nonce: id.nonce,
      openid: acct?.openid ?? '',
    }),
    signal: AbortSignal.timeout(10_000),
  })
  if (!res.ok) throw new Error(`uskey 签名器 HTTP ${res.status}`)
  const out = await res.json()
  if (!out?.uskey || !out?.qimei36) throw new Error('uskey 签名器回包缺字段')
  USKEY_STATE.convId = id.conversationId
  USKEY_STATE.respId = id.responseId
  USKEY_STATE.nonce = id.nonce
  USKEY_STATE.uskey = out.uskey
  USKEY_STATE.qimei36 = out.qimei36
  USKEY_STATE.guid = acct?.guid ?? ''
  USKEY_STATE.mintedAt = Date.now()
}

/**
 * 模型网关要求的 `Ual-Access-MarvisExt`（真签版）。
 * uskey 每请求现签；qimei36 必须与 TLV 两处一致（签名器保证）。
 */
async function marvisExtReal(acct, model = 'deepseek-v4-pro-external') {
  await signUskey(acct, model)
  return JSON.stringify({
    qimei36: USKEY_STATE.qimei36,
    osVersion: 'Windows-10-10.0.26200',
    guid: acct.guid ?? '',
    uskey: USKEY_STATE.uskey,
    nonce: USKEY_STATE.nonce,
    reqScene: 1,
    taskType: 'user',
    clientVersion: acct.clientVersion ?? CLIENT_VERSION,
    clientPlatform: 'Windows',
    clientPlatformVersion: '1.60.3400.35',
    isIoa: false,
  })
}
""".replace('{SIGNER}', SIGNER)

PAT_MARVIS_EXT = re.compile(
    r"/\*\*\n \* 模型网关要求的 `Ual-Access-MarvisExt`。\*[\s\S]*?^function marvisExt\(acct\) \{[\s\S]*?^\}",
    re.M)

# ---------- llmHeaders 改 async + 真值 ----------
OLD_LLM_HEAD = """function llmHeaders(acct, opts = {}) {
  return {"""
NEW_LLM_HEAD = """async function llmHeaders(acct, opts = {}) {
  if (!USKEY_STATE.uskey) await marvisExtReal(acct)
  return {"""

OLD_LLM_TAIL = """    'Marvis-AgentTag': opts.agentTag ?? 'auto_discovery',
    'Marvis-Conversation-ID': opts.conversationId ?? '',
    'Marvis-Response-ID': opts.responseId ?? '',
    'Marvis-Scene': opts.scene ?? SCENE,
    'Marvis-Protocol-Version': '1000',
    'X-Device-GUID': acct.guid ?? '',
    'Ual-Access-MarvisExt': marvisExt(acct),
  }
}"""
NEW_LLM_TAIL = """    'Marvis-AgentTag': 'auto_discovery',
    'Marvis-Conversation-ID': USKEY_STATE.convId,
    'Marvis-Response-ID': USKEY_STATE.respId,
    'Marvis-Scene': SCENE,
    'Marvis-Protocol-Version': '1000',
    'X-Device-GUID': acct.guid ?? '',
    'Ual-Access-MarvisExt': marvisExtRealSync(),
  }
}

/** 已签好的 MarvisExt（llmHeaders 用；uskey 已在入口现签） */
function marvisExtRealSync() {
  return JSON.stringify({
    qimei36: USKEY_STATE.qimei36,
    osVersion: 'Windows-10-10.0.26200',
    guid: USKEY_STATE.guid ?? '',
    uskey: USKEY_STATE.uskey,
    nonce: USKEY_STATE.nonce,
    reqScene: 1,
    taskType: 'user',
    clientVersion: CLIENT_VERSION,
    clientPlatform: 'Windows',
    clientPlatformVersion: '1.60.3400.35',
    isIoa: false,
  })
}"""

# ---------- chat() 按 body.model 现签 ----------
OLD_CHAT = """    headers = llmHeaders(acct, { agentTag: 'auto_discovery' })"""
NEW_CHAT = """    headers = await (async () => {
      await marvisExtReal(acct, parsed?.model)
      return llmHeaders(acct, { agentTag: 'auto_discovery' })
    })()"""

changed = data

# 1. 插入签名块（放在「── 请求头 ──」锚点前；若原 marvisExt 存在则整体替换）
anchor = "// ── 请求头 ─────────────────────────────────────────────────────────────────"
if anchor not in changed:
    print('[FAIL] 找不到 请求头 anchor'); sys.exit(1)
changed = changed.replace(anchor, NEW_MARVIS_EXT + "\n" + anchor, 1)

m = PAT_MARVIS_EXT.search(changed)
if m:
    changed = PAT_MARVIS_EXT.sub('', changed, count=1)
    print('[ok] 原 marvisExt 已移除')
else:
    print('[warn] 未找到原 marvisExt（可能已打过补丁），继续')

# 2. llmHeaders 头改 async
if OLD_LLM_HEAD in changed:
    changed = changed.replace(OLD_LLM_HEAD, NEW_LLM_HEAD, 1)
    print('[ok] llmHeaders -> async')
else:
    print('[skip] llmHeaders 已是 async')

# 3. llmHeaders 尾部替换
if OLD_LLM_TAIL in changed:
    changed = changed.replace(OLD_LLM_TAIL, NEW_LLM_TAIL, 1)
    print('[ok] llmHeaders 尾部 + marvisExtRealSync 注入')
else:
    print('[skip] llmHeaders 尾部已替换')

# 4. chat() 调用点
if OLD_CHAT in changed:
    changed = changed.replace(OLD_CHAT, NEW_CHAT, 1)
    print('[ok] chat() 按 body.model 现签')
else:
    print('[skip] chat() 已是动态签名')

# 5. CLIENT_VERSION 对齐真客户端
OLD_VER = "const CLIENT_VERSION = '1.60.3300.765'"
NEW_VER = "const CLIENT_VERSION = '1.60.3400.795'"
if OLD_VER in changed:
    changed = changed.replace(OLD_VER, NEW_VER, 1)
    print('[ok] CLIENT_VERSION -> 1.60.3400.795')
else:
    print('[skip] CLIENT_VERSION 无需改')

# 6. 模型表扩展（hy3 / HY-Vision 实测可用槽位，二选一锚点兼容）
OLD_TABLE = "  ['deepseek-v4-pro-external', 'DeepSeek V4.1 Flash', 1_000_000, { tools: true, vision: true }],"
NEW_TABLE = OLD_TABLE + """
  ['hy3', 'Hunyuan hy3', 1_000_000, { tools: true, vision: false }],
  ['HY-Vision-2.0-instruct', 'HY Vision 2.0', 1_000_000, { tools: false, vision: true }],"""
if "'hy3'" not in changed and OLD_TABLE in changed:
    changed = changed.replace(OLD_TABLE, NEW_TABLE, 1)
    print('[ok] 模型表 +hy3 +HY-Vision')
else:
    print('[skip] 模型表已含 hy3 或锚点不符')

open(SRC, 'w', encoding='utf-8').write(changed)
print('[done] 补丁写入', SRC)
print('下一步：node --check 语法自检 -> docker cp 回容器 -> docker restart magpie')
