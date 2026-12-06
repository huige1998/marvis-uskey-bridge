#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
uskey 签名服务（HTTP）—— 腾讯 Marvis uskey 本机签名桥
====================================================

上游 2026-11-18 起 uskey 门禁：`/v1/chat/completions` 校验 uskey 必须按本次
请求的 bus_info 由 QIMEI 算法现签，随机串一律 4100404 风控拦截。

算法出处：MiraiHub PR #55（开源逆向实现）
  uskey = custom_b64(header24 || AES-128-CBC(K_AES, IV=K_AES, TEA 双反馈流))
  · 自定义 base64 字母表、TEA 16 轮双反馈、keystream = C_CONST ^ dev18[2:18]
  · 产物 504 字符 / 376 字节 / 前缀恒 CsDVDCER

服务形态：POST /sign 现签一块 uskey，GET /health 探活。

⚠️ 部署位置：宿主机（非容器）。喜鹊 magpie 容器内经 172.17.0.1:<PORT> 访问。
   （NO_PROXY 已含 172.17.0.1，容器 fetch 直达。）

环境变量（全部必填，本仓库不含任何真实凭据）：
  USKEY_QIMEI    36 位设备指纹（从本机腾讯 Beacon 数据库 bc_*.db 明文 JSON 挖出）
  USKEY_ALGO_DIR 算法包根目录（需含 admin/platform/marvis/core/uskey_local.py，
                 即 MiraiHub PR #55 的 uskey_local.py）

用法：
  USKEY_QIMEI=xxx USKEY_ALGO_DIR=/root/uskey-algo python3 uskey_signer.py
  # 或常驻（推荐）：
  systemd-run --unit=uskey-signer --property=Restart=always \
    --property=Environment="USKEY_QIMEI=xxx" \
    --property=Environment="USKEY_ALGO_DIR=/root/uskey-algo" \
    /usr/bin/python3 /path/to/uskey_signer.py

API：
  GET  /health -> {"ok": true, "algo": "miraihub-pr55"}
  POST /sign   body: {agentTag, conversationId, responseId, scene, model, nonce, openid}
              ->   {uskey, qimei36, ms}

坑位备忘：
  · 18617 常被 agentrouter_forward_proxy 占用，默认用 18618
  · nohup + ssh 后台必被会话退出杀掉，必须 systemd-run
  · 日志打 stdout（journalctl -u uskey-signer 可查），/sign 每次命中打一行 SIGN
"""
import json
import os
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler

ALGO_DIR = os.environ.get('USKEY_ALGO_DIR', '')
QIMEI = os.environ.get('USKEY_QIMEI', '')
PORT = int(os.environ.get('USKEY_PORT', '18618'))

if not QIMEI:
    raise SystemExit('[FAIL] 缺环境变量 USKEY_QIMEI（36 位 qimei36 设备指纹）')
if ALGO_DIR:
    sys.path.insert(0, ALGO_DIR)
try:
    from admin.platform.marvis.core import uskey_local as U
except ImportError as exc:
    raise SystemExit(f'[FAIL] 找不到算法包 admin.platform.marvis.core（USKEY_ALGO_DIR={ALGO_DIR!r}）：{exc}')


def bus_info(agent_tag, conversation_id, response_id, scene, model, nonce, openid):
    """bus_info 七字段固定顺序 —— 与请求头 Marvis-* 一字不差。
    md5(bus_info) 写进 TLV，错一个字符整块 uskey 作废。"""
    return ('marvisAgentTag=' + str(agent_tag) +
            '&marvisConversationID=' + str(conversation_id) +
            '&marvisResponseID=' + str(response_id) +
            '&marvisScene=' + str(scene) +
            '&model=' + str(model) +
            '&nonce=' + str(nonce) +
            '&originOpenID=' + str(openid))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # 静音 access log，SIGN 命中另行打印

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/health':
            self._json(200, {'ok': True, 'algo': 'miraihub-pr55'})
        else:
            self._json(404, {'error': 'not found'})

    def do_POST(self):
        if self.path != '/sign':
            self._json(404, {'error': 'not found'})
            return
        try:
            n = int(self.headers.get('Content-Length', 0))
            req = json.loads(self.rfile.read(n) or b'{}')
            uskey = U.mint_uskey(QIMEI, bus_info(
                req.get('agentTag', 'auto_discovery'),
                req.get('conversationId', ''),
                req.get('responseId', ''),
                req.get('scene', 'preload_summary'),
                req.get('model', 'deepseek-v4-pro-external'),
                req.get('nonce', ''),
                req.get('openid', ''),
            ))
            print(f"SIGN agent={req.get('agentTag')} conv={str(req.get('conversationId', ''))[:24]} "
                  f"model={req.get('model')} uskey_len={len(uskey)}", flush=True)
            self._json(200, {'uskey': uskey, 'qimei36': QIMEI, 'ms': 0})
        except Exception as exc:  # noqa: BLE001
            self._json(500, {'error': str(exc)[:300]})


if __name__ == '__main__':
    srv = HTTPServer(('0.0.0.0', PORT), Handler)
    print(f'uskey signer on :{PORT}, qimei36={QIMEI[:8]}...', flush=True)
    srv.serve_forever()
