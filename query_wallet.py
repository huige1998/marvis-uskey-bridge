#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Marvis 令牌钱包查询 —— 账号级共享额度（三模型同池）
==================================================

POST /v3/marvis_get_wallet，md5 签名（业务接口，与 uskey 无关）。

签名坑（实测 403→200 的差异全在这）：
  · nonce 必须是 4 位数字（插件实现是 1000+random(9000)），不是 uuid hex
  · Content-Type 必须带 charset：application/json; charset=utf-8
  · Accept: */*

环境变量：MARVIS_OPENID / MARVIS_GUID / MARVIS_TOKEN（同 probe_models.py）

返回字段：
  total_tokens 总额度 | used_tokens 已用 | avail_tokens 可用 | frozen_tokens 冻结
  额度是账号级令牌池，所有模型一起扣，无按模型分账。
"""
import hashlib
import json
import os
import time
import urllib.request
import urllib.error

OPENID = os.environ.get('MARVIS_OPENID', '')
GUID = os.environ.get('MARVIS_GUID', '')
TOKEN = os.environ.get('MARVIS_TOKEN', '')
ACCESS_KEY = os.environ.get('MARVIS_ACCESS_KEY', '')  # 明文硬编码在 Marvis 渲染层，自行提取
for name, val in [('MARVIS_OPENID', OPENID), ('MARVIS_GUID', GUID),
                  ('MARVIS_TOKEN', TOKEN), ('MARVIS_ACCESS_KEY', ACCESS_KEY)]:
    if not val:
        raise SystemExit(f'[FAIL] 缺环境变量 {name}')

BROWSER_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
              'Marvis/1.60.3300.408 Chrome/152.0.7977.130 Electron/44.7.0 Safari/537.36')

body = '{}'
ts = str(int(time.time() * 1000))
nonce = str(1000 + int(time.time()) % 9000)  # 4 位数字
sign = hashlib.md5((body + ts + ACCESS_KEY + nonce).encode()).hexdigest()

H = {
    'Accept': '*/*',
    'Content-Type': 'application/json; charset=utf-8',
    'User-Agent': BROWSER_UA,
    'Ual-Access-Openid': OPENID,
    'Ual-Access-Access-Token': TOKEN,
    'Ual-Access-Login-Type': '1',
    'Ual-Access-Guid': GUID,
    'Ual-Access-Businessid': 'marvis_client',
    'Ual-Access-Timestamp': ts,
    'Ual-Access-Nonce': nonce,
    'Ual-Access-Signature': sign,
}
req = urllib.request.Request('https://yybadaccess.3g.qq.com/v3/marvis_get_wallet',
                             data=body.encode(), headers=H, method='POST')
try:
    r = urllib.request.urlopen(req, timeout=30)
    d = json.loads(r.read())
    w = d.get('data') or {}
    print(f"total={w.get('total_tokens')} used={w.get('used_tokens')} "
          f"avail={w.get('avail_tokens')} frozen={w.get('frozen_tokens')}")
except urllib.error.HTTPError as e:
    print('HTTP', e.code, e.read()[:300].decode('utf-8', 'replace'))
