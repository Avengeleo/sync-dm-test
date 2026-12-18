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


# ── 2026-12-18 补：全链路用例用的带缓冲客户端（test_21）──
# CsBiWsClient.recv_until 会丢掉途中不匹配的帧；等 focus.ack 时可能正好来了 message.new，
# 这里把没匹配上的帧留在缓冲区，后面 wait 先从缓冲区找。


class CsBiWsBuffered(CsBiWsClient):
    def __init__(self, url, token, timeout=10):
        super().__init__(url, token, timeout)
        self._buf = []

    def wait(self, pred, what, timeout=None):
        """等一帧满足 pred 的（先查缓冲区），超时抛 TimeoutError。"""
        for i, f in enumerate(self._buf):
            if pred(f):
                return self._buf.pop(i)
        end = time.time() + (timeout or self.timeout)
        while time.time() < end:
            f = self._recv(max(0.1, end - time.time()))
            if f is None:
                continue
            if pred(f):
                return f
            self._buf.append(f)
        raise TimeoutError(f"未在 {timeout or self.timeout}s 内收到 {what}")

    def none_within(self, pred, seconds):
        """seconds 秒内（含缓冲区）有没有满足 pred 的帧：没有返回 True。"""
        try:
            self.wait(pred, "", timeout=seconds)
            return False
        except TimeoutError:
            return True

    def focus(self, session_id):
        """上报当前打开的会话（空字符串表示没打开），返回 focus.ack 整帧。"""
        self._req += 1
        rid = str(self._req)
        self._send({"type": "focus", "reqId": rid, "sessionId": session_id})
        return self.wait(lambda f: f.get("type") == "focus.ack" and f.get("reqId") == rid, "focus.ack")

    def event(self, typ, timeout=None, **data):
        """等一条下行事件 typ，data 里的字段都相等（只比较给出的字段）。"""
        def hit(f):
            d = f.get("data") or {}
            return f.get("type") == typ and all(d.get(k) == v for k, v in data.items())
        return self.wait(hit, f"{typ} {data}", timeout)
