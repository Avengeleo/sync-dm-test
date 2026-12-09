"""客服工作台 WebSocket 自测客户端（bi-api 的 /admin/cs/ws，转到 assistant-gateway 的 /cs/admin/v1/ws）。

协议见 sync-bi-web/src/components/CsConsole/connection/protocol.js：JSON 文本帧，
上行 {"type":"login","reqId":"1","token":"…"}，应答 {"type":"login.ack","reqId":"1","code":0,"msg":"","data":{…}}。
"""

import json
import time

import websocket  # websocket-client


class CsBiWsClient:
    def __init__(self, url, token, timeout=10):
        self.url = url
        self.token = token
        self.timeout = timeout
        self.ws = None
        self._req = 0

    def connect(self):
        self.ws = websocket.create_connection(self.url, timeout=self.timeout)

    def login(self):
        """连上后第一帧 login；返回 login.ack 整帧（code、msg、data 同 GET /me）。"""
        self._req += 1
        self._send({"type": "login", "reqId": str(self._req), "token": self.token})
        return self.recv_until(lambda f: f.get("type") == "login.ack", "login.ack")

    def collect(self, seconds):
        """在 seconds 秒内收到的所有帧（不含超时），用来观察断线后是否有推送。"""
        out = []
        end = time.time() + seconds
        while time.time() < end:
            frame = self._recv(max(0.1, end - time.time()))
            if frame is not None:
                out.append(frame)
        return out

    def recv_until(self, pred, what):
        end = time.time() + self.timeout
        while time.time() < end:
            frame = self._recv(max(0.1, end - time.time()))
            if frame is not None and pred(frame):
                return frame
        raise TimeoutError(f"未在 {self.timeout}s 内收到 {what}")

    def close(self):
        if self.ws is not None:
            try:
                self.ws.close()
            finally:
                self.ws = None

    # ── 内部 ──

    def _send(self, obj):
        self.ws.send(json.dumps(obj))

    def _recv(self, timeout):
        self.ws.settimeout(timeout)
        try:
            raw = self.ws.recv()
        except websocket.WebSocketTimeoutException:
            return None
        if not raw:
            return None
        return json.loads(raw)
