"""私人助理客户端。

两种访问方式：
- gateway 直连（本地自测）：assistant-gateway 的 /cs/admin/v1/*，
  鉴权头 X-Cs-Internal-Token（和 admin.internalToken 相同）+ X-Cs-Admin-Id（BI 账号 ID）。
  超级管理员再加 X-Cs-Super-Admin: 1。
- bi-api 反代（测试环境）：bi-admin 的 /admin/cs/admin/v1/*，鉴权头 X-Chat-admin（BI 登录 token）。

成功码：私人助理接口返回 code = 0（assistant-gateway 的 CodeOK），
不是其它 BI 接口的 200，所以这里统一用 CS_OK。
"""

import requests

from common.http_client import BaseClient
from cs_test.member_codec import decode, encode

# 私人助理接口的成功码（sync-dm-im/im-common/proto/assistantsrv/errcode.go: CodeOK = 0）
CS_OK = 0

GATEWAY_PREFIX = "/cs/admin/v1"
BI_PREFIX = "/admin/cs/admin/v1"
BI_INTERNAL_ME = "/admin/cs/internal/v1/me"


class CsBiClient(BaseClient):
    def __init__(self, base_url, prefix, headers=None, timeout=15):
        super().__init__(base_url, timeout=timeout, default_headers=headers or {})
        self.prefix = prefix

    def me(self, auth=True):
        return self.get(f"{self.prefix}/me", auth=auth)

    def set_status(self, status):
        return self.post(f"{self.prefix}/me/status", json={"status": status})

    def serving(self, auth=True):
        return self.get(f"{self.prefix}/sessions/serving", auth=auth)

    def pending(self, auth=True):
        return self.get(f"{self.prefix}/sessions/pending", auth=auth)

    def records(self, auth=True, **params):
        return self.get(f"{self.prefix}/records", params=params or None, auth=auth)

    def config_agents(self, auth=True):
        return self.get(f"{self.prefix}/config/agents", auth=auth)

    # ── 接待操作（会话由会员发第一条消息创建，见 tests/test_07_member_flow.py）──

    def session_detail(self, session_id):
        # 不能叫 session：BaseClient 里 self.session 是 requests.Session，会把同名方法遮住
        return self.get(f"{self.prefix}/sessions/{session_id}")

    def timeline(self, user_id, before_seq=0, limit=20):
        """对话区：按用户跨会话往前翻，msgs 的 body 是明文 BMessage 的 Base64。"""
        params = {"limit": limit}
        if before_seq:
            params["beforeSeq"] = before_seq
        return self.get(f"{self.prefix}/users/{user_id}/timeline", params=params)

    def reply(self, session_id, body_b64, client_msg_id, msg_type=1):
        """客服回复：body_b64 是明文 BMessage 的 Base64（cs_test.member_crypto.bi_reply_body）。"""
        return self.post(f"{self.prefix}/sessions/{session_id}/messages",
                         json={"clientMsgId": client_msg_id, "msgType": msg_type, "body": body_b64})

    def read_session(self, session_id, read_seq):
        return self.post(f"{self.prefix}/sessions/{session_id}/read", json={"readSeq": read_seq})

    def end(self, session_id):
        return self.post(f"{self.prefix}/sessions/{session_id}/end", json={})

    # ── 客服配置（第 10 节）──

    def _request(self, method, path, json=None, auth=True):
        h = dict(self.default_headers) if auth else {}
        h["Content-Type"] = "application/json"
        resp = self.session.request(method, self.base_url + path, json=json, headers=h, timeout=self.timeout)
        return self._wrap(resp)

    def put(self, path, json=None, auth=True):
        return self._request("PUT", path, json=json, auth=auth)

    def delete(self, path, auth=True):
        return self._request("DELETE", path, auth=auth)

    def internal_me(self, internal_token):
        """bi-api 内部接口，只在 bi-api 模式下有意义（assistant-gateway 不提供这个路径）。"""
        return self.get(
            BI_INTERNAL_ME,
            headers={"X-Cs-Internal-Token": internal_token},
            auth=False,
        )


class CsMemberClient:
    """会员侧 http-gateway /cs/v1（protobuf）。

    鉴权头 Authorization: <token>:<userId>，http-gateway 用 identify 服务校验 token，
    再把 userId 写进上下文（userId 以登录态为准，body 里的 userId 只是占位）。
    """

    def __init__(self, base_url, token, user_id, timeout=15):
        self.base_url = base_url.rstrip("/")
        self.user_id = int(user_id)
        self.timeout = timeout
        self.auth = f"{token}:{user_id}"
        self.session = requests.Session()

    def call(self, path, req_msg, req_values, resp_msg, auth=True):
        headers = {"Content-Type": "application/x-protobuf"}
        if auth:
            headers["Authorization"] = self.auth
        resp = self.session.post(
            self.base_url + path,
            data=encode(req_msg, req_values),
            headers=headers,
            timeout=self.timeout,
        )
        body = None
        # 200 且空响应体是合法的 protobuf（全部字段为默认值），也要解码成默认值
        if resp.status_code == 200:
            body = decode(resp_msg, resp.content)
        return resp.status_code, body

    def summary(self, client_type=2):
        return self.call("/cs/v1/summary", "CsSummaryReq",
                         {"clientType": client_type, "userId": self.user_id}, "CsSummaryResp")

    def msg_by_seq(self, base_seq=0, count=30, direction=1, client_type=2):
        return self.call("/cs/v1/msg/by_seq", "CsMsgBySeqReq",
                         {"direction": direction, "baseSeq": base_seq, "count": count,
                          "clientType": client_type, "userId": self.user_id}, "CsMsgBySeqResp")

    def key(self):
        return self.call("/cs/v1/key", "CsKeyReq", {"userId": self.user_id}, "CsKeyResp")

    def mute(self, on, client_type=2):
        return self.call("/cs/v1/mute", "CsMuteReq",
                         {"mute": on, "clientType": client_type, "userId": self.user_id}, "CsMuteResp")


# ── 2026-12-18 补：会话记录的消息（test_22）──

def _record_messages(self, session_id):
    """单条会话的全部消息（含仅后台可见的系统提示），按 seq 升序，body 是明文 BMessage 的 Base64。"""
    return self.get(f"{self.prefix}/records/{session_id}/messages")


CsBiClient.record_messages = _record_messages
