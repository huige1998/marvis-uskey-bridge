#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Marvis 上游模型槽位探测 —— 哪些模型名真的能用
================================================

上游按请求体 model 字段路由，槽位按账号/套餐下发：槽位表里有 ≠ 这个号能用。
本脚本对候选槽位逐个发真实请求（uskey 按各自 model 现签），看上游真实路由
（响应体 model 字段回真名）。

环境变量（全部必填）：
  MARVIS_OPENID       账号 openid
  MARVIS_GUID         设备 guid
  MARVIS_TOKEN        accessToken（mv_ 开头）
  USKEY_QIMEI         36 位设备指纹
  USKEY_ALGO_DIR      算法包根（admin/platform/marvis/core/uskey_local.py）

用法：
  MARVIS_OPENID=... MARVIS_GUID=... MARVIS_TOKEN=... \
  USKEY_QIMEI=... USKEY_ALGO_DIR=/root/uskey-algo \
  python3 probe_models.py

已知结论（2026-12-07 实测，普通个人账号）：
  ✅ deepseek-v4-pro-external -> deepseek-v4-1-flash-261017
  ✅ main-auto               -> 同上（重名槽位）
  ✅ hy3                     -> hy4-flash（槽位名 hy3，真身四代）
  ✅ HY-Vision-2.0-instruct  -> 自身（视觉理解，非生视频）
  ❌ gpt-5.4-* / claude-*    -> 4130001 无效模型id（套餐未授权）
"""
import json
import os
import sys
import uuid
import secrets
import urllib.request
import urllib.error

sys.path.insert(0, os.environ.get('USKEY_ALGO_DIR', ''))
try:
    from admin.platform.marvis.core import uskey_local as U
except ImportError as exc:
    raise SystemExit(f'[FAIL] 缺算法包（USKEY_ALGO_DIR）：{exc}')

OPENID = os.environ.get('MARVIS_OPENID', '')
GUID = os.environ.get('MARVIS_GUID', '')
TOKEN = os.environ.get('MARVIS_TOKEN', '')
QIMEI = os.environ.get('USKEY_QIMEI', '')
for name, val in [('MARVIS_OPENID', OPENID), ('MARVIS_GUID', GUID),
                  ('MARVIS_TOKEN', TOKEN), ('USKEY_QIMEI', QIMEI)]:
    if not val:
        raise SystemExit(f'[FAIL] 缺环境变量 {name}')

MODELS = [
    'deepseek-v4-pro-external',
    'main-auto',
    'hy3',
    'HY-Vision-2.0-instruct',
    # 以下实测 400 无效模型id，保留在表里方便换账号后复测
    'gpt-5.4-2026-03-05',
    'claude-sonnet-4-6',
    'claude-opus-4-6',
]


def probe(model):
    conv = 'conv_' + secrets.token_hex(16)
    resp = str(uuid.uuid4())
    nonce = str(uuid.uuid4())
    bus = ('marvisAgentTag=auto_discovery&marvisConversationID=' + conv +
           '&marvisResponseID=' + resp + '&marvisScene=preload_summary&model=' + model +
           '&nonce=' + nonce + '&originOpenID=' + OPENID)
    uskey = U.mint_uskey(QIMEI, bus)
    ext = json.dumps({
        'qimei36': QIMEI, 'osVersion': 'Windows-10-10.0.26200', 'guid': GUID,
        'uskey': uskey, 'nonce': nonce, 'reqScene': 1, 'taskType': 'user',
        'clientVersion': '1.60.3400.795', 'clientPlatform': 'Windows',
        'clientPlatformVersion': '1.60.3400.35', 'isIoa': False,
    }, separators=(',', ':'))
    H = {
        'Accept': 'application/json', 'Content-Type': 'application/json',
        'User-Agent': 'AsyncOpenAI/Python 2.32.0',
        'Authorization': 'Bearer placeholder',
        'Ual-Access-Openid': OPENID,
        'Ual-Access-Access-Token': TOKEN,
        'Ual-Access-Login-Type': '1',
        'Ual-Access-Guid': GUID,
        'Marvis-AgentTag': 'auto_discovery',
        'Marvis-Conversation-ID': conv,
        'Marvis-Response-ID': resp,
        'Marvis-Scene': 'preload_summary',
        'Marvis-Protocol-Version': '1000',
        'X-Device-GUID': GUID,
        'Ual-Access-MarvisExt': ext,
    }
    body = json.dumps({'model': model,
                       'messages': [{'role': 'user', 'content': '回复两个字：成功'}],
                       'stream': False, 'max_tokens': 32}).encode()
    req = urllib.request.Request('https://yybadaccess.3g.qq.com/v1/chat/completions',
                                 data=body, headers=H, method='POST')
    try:
        r = urllib.request.urlopen(req, timeout=60)
        out = json.loads(r.read())
        content = (out.get('choices') or [{}])[0].get('message', {}).get('content', '')
        return r.status, out.get('model'), content[:36].replace('\n', ' ')
    except urllib.error.HTTPError as e:
        return e.code, None, e.read()[:150].decode('utf-8', 'replace').replace('\n', ' ')


for m in MODELS:
    try:
        code, rmodel, snippet = probe(m)
        print(f'{m:45s} -> HTTP {code} resp_model={rmodel} | {snippet}', flush=True)
    except Exception as e:  # noqa: BLE001
        print(f'{m:45s} -> EXC {e}', flush=True)
print('PROBE_DONE')
