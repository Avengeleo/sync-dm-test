"""会员侧私人助理长连接客户端（im-gateway，命令 0x7001～0x7008）。

在 im_test.client.ImWsClient 上加私人助理命令，连接、CM_LOGIN、帧格式都沿用它。
和 ImWsClient 的区别：等某个命令时，途中收到的其他私人助理帧（例如发第一条消息时先到的欢迎语
0x7004）不丢，放进缓冲区，后面 recv_cs 先从缓冲区里找。

注意：
- 下行 0x7002/0x7004/0x7006/0x7008/0x7009 受版本兼容门控制（0x7009 于 2026-12-09 补进门槛表）。App（client_type=0）要达到门槛：
  超签和通配渠道 2.32.0（2026-12-14 起，原 2.31.0），上架渠道（1/3/2/4/6）1.5.6；H5（client_type=2）不门控。
- 会员上行只接受密文（encrypt=1），见 cs_test/member_crypto.py。
"""

import time
import uuid

import websocket  # websocket-client

from cs_test.member_codec import CS_CHAT_MSG_TYPE, CS_MSG_TYPE, decode, encode
from cs_test.member_crypto import CS_MSG_TYPE_OF, member_cipher, text_bmessage
from im_test import frame
from im_test.client import ImWsClient, NON_ERR

CS_CHAT = 0x7001
CS_CHAT_ACK = 0x7002
CS_MSG_DELIVER_ACK = 0x7003
CS_MSG_DELIVER = 0x7004
CS_READ = 0x7005
CS_READ_ACK = 0x7006
CS_FOCUS = 0x7007
CS_UNREAD_DELIVER = 0x7008

_CS_MIN, _CS_MAX = 0x7000, 0x70FF

__all__ = [
    "CsWsClient", "NON_ERR",
    "CS_CHAT", "CS_CHAT_ACK", "CS_MSG_DELIVER_ACK", "CS_MSG_DELIVER",
    "CS_READ", "CS_READ_ACK", "CS_FOCUS", "CS_UNREAD_DELIVER",
]


class CsWsClient(ImWsClient):
    """key 是 /cs/v1/key 的返回（assistantPublicKey、assistantKeyVer、assistantUid），发消息前必须设置。"""

    def __init__(self, *args, key=None, lang="zh-CN", **kwargs):
        super().__init__(*args, **kwargs)
        self.key = key
        self.lang = lang
        self._cs_buffer = []  # [(cmd, body)]，等别的命令时收到的私人助理帧

    def _recv_frame(self, deadline):
        self.ws.settimeout(max(0.1, deadline - time.time()))
        try:
            data = self.ws.recv()
        except (websocket.WebSocketTimeoutException, TimeoutError):
            return None
        if isinstance(data, str) or not data:
            return None
        return frame.parse_frame(data)

    def recv_cs(self, cmd, timeout=None, match=None):
        """等一帧私人助理命令 cmd（match 可再按解出的内容过滤），返回原始 body。超时抛 TimeoutError。
        途中收到的其他私人助理帧留在缓冲区，非私人助理帧丢弃（心跳、其他推送）。"""
        msg_name = _DECODE_AS.get(cmd)

        def hit(c, body):
            return c == cmd and (match is None or match(decode(msg_name, body)))

        for i, (c, body) in enumerate(self._cs_buffer):
            if hit(c, body):
                del self._cs_buffer[i]
                return body
        deadline = time.time() + (timeout or self.timeout)
        while time.time() < deadline:
            got = self._recv_frame(deadline)
            if got is None:
                continue
            c, body = got
            if hit(c, body):
                return body
            if _CS_MIN <= c <= _CS_MAX:
                self._cs_buffer.append((c, body))
        raise TimeoutError(f"未在 {timeout or self.timeout}s 内收到 cmd=0x{cmd:04x}")

    # ── 上行 ──

    def send_text(self, text, client_msg_id=None, client_version="", ack_timeout=None):
        """CS_CHAT 发一条文字，等 CS_CHAT_ACK。返回 {errcode, seq, sendtime, client_msg_id}。"""
        return self.send_bmessage(CS_MSG_TYPE["CS_TEXT_MSG"], text_bmessage(text), client_msg_id,
                                  client_version, ack_timeout)

    def send_attachment(self, kind, bmessage, client_msg_id=None, client_version="", ack_timeout=None):
        """CS_CHAT 发一条图片、文件或语音。bmessage 是明文 BMessage 字段（member_crypto.sample_attachment）。
        帧里没有任何附件字段，只有 contentType；地址和 teaKey 都在加密的 BMessage 里。"""
        return self.send_bmessage(CS_MSG_TYPE_OF[kind], encode("BMessage", bmessage), client_msg_id,
                                  client_version, ack_timeout)

    def send_bmessage(self, content_type, plain, client_msg_id=None, client_version="", ack_timeout=None, s_content=None):
        """CS_CHAT 发一条已经序列化好的明文 BMessage（这里加密），等 CS_CHAT_ACK。
        content_type 是 CsMsgType（1 文字、2 图片、3 文件、4 语音）。
        s_content 非空时直接作为 MESChat.sContent（用于负向测试，如坏 padding）。"""
        if not self.key:
            raise ValueError("先用 /cs/v1/key 的返回设置 key")
        client_msg_id = client_msg_id or "cs-selftest-" + uuid.uuid4().hex
        body = encode("CsChat", {
            "chat": {
                "sToId": self.key["assistantUid"],
                "sFromId": self.user_id,
                "sMsgId": client_msg_id,
                "msgType": CS_CHAT_MSG_TYPE,
                "encrypt": 1,
                "sContent": s_content if s_content is not None else member_cipher(plain, self.key["assistantPublicKey"]),
                "encryptVersion": self.key["assistantKeyVer"],
            },
            "contentType": content_type,
            "lang": self.lang,
            "clientVersion": client_version or (self.app_version or ""),
        })
        self._send(CS_CHAT, body)
        ack = decode("CsChatAck", self.recv_cs(
            CS_CHAT_ACK, ack_timeout, match=lambda m: m["ack"] and m["ack"]["sMsgId"] == client_msg_id))
        return {
            "errcode": ack["ack"]["errcode"],
            "seq": ack["seq"],
            "sendtime": ack["ack"]["sendtime"],
            "client_msg_id": client_msg_id,
        }

    def read(self, read_seq, timeout=None):
        """CS_READ 上报已读，等 CS_READ_ACK。返回解出的 CsReadAck。"""
        self._send(CS_READ, encode("CsRead", {"readSeq": read_seq}))
        return decode("CsReadAck", self.recv_cs(CS_READ_ACK, timeout))

    def focus(self, open_=True):
        """CS_FOCUS 进入或离开会话页，服务端不回帧。"""
        self._send(CS_FOCUS, encode("CsFocus", {"open": open_}))

    def deliver_ack(self, deliver):
        """CS_MSG_DELIVER_ACK：对收到的一条 CsMsgDeliver 回确认，服务端不回帧。"""
        chat = deliver["chat"] or {}
        self._send(CS_MSG_DELIVER_ACK, encode("MESChatDeliveredAck", {
            "sFromId": chat.get("sFromId"),
            "sToId": chat.get("sToId"),
            "sMsgId": chat.get("sMsgId"),
            "msgTime": chat.get("msgTime"),
        }))

    # ── 下行 ──

    def recv_deliver(self, timeout=None, match=None):
        """等一条 CS_MSG_DELIVER，返回解出的 CsMsgDeliver（dict）。"""
        return decode("CsMsgDeliver", self.recv_cs(CS_MSG_DELIVER, timeout, match))

    def expect_no_cs(self, cmd, timeout=6, match=None):
        """断言 timeout 内收不到该命令（版本门控）：收不到返回 True，收到返回 False。"""
        try:
            self.recv_cs(cmd, timeout, match)
            return False
        except TimeoutError:
            return True


_DECODE_AS = {
    CS_CHAT_ACK: "CsChatAck",
    CS_MSG_DELIVER: "CsMsgDeliver",
    CS_READ_ACK: "CsReadAck",
    CS_UNREAD_DELIVER: "CsUnreadDeliver",
}


# ── 2026-12-09 补：客服已读回执（sync-dm-im c4924d7）──
# 服务端 → 会员，帧体 CsPeerReadDeliver。只有客服 AgentRead 让会员维度的已读位置实际前移时才推；
# 和其它下行一样受版本门控（im-common/gate 的 CmdCsPeerReadDeliver），H5 不门控。
CS_PEER_READ_DELIVER = 0x7009
_DECODE_AS[CS_PEER_READ_DELIVER] = "CsPeerReadDeliver"
__all__.append("CS_PEER_READ_DELIVER")
