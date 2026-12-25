"""限时消息用例的会话封装:单聊、普通群、社群用同一套方法,用例只写一遍。

A 发消息、设时长;B 收消息。单聊的保持由 B 操作(服务端按操作人自己那份副本查原消息),
普通群和社群的保持由 A(群主 / 管理员)操作。
"""

import json
import os
import time
import uuid

from im_test import proto_min
from im_test.client import NON_ERR, TTL_CMDS

DAY = 86400
WEEK = 7 * DAY
STORE_TIMEOUT = 45  # 消息经 Kafka 异步落库,轮询等待的上限

# 留给第二天验证真实删除的消息(test_35),不入库
PENDING_FILE = os.path.join(os.path.dirname(__file__), ".ttl_pending.json")


class TtlConv:
    def __init__(self, kind, a, b, http_b, conv_id=None):
        self.kind, self.a, self.b, self.http_b = kind, a, b, http_b
        self.id_for_a = conv_id or b.user_id   # A 看到的 convId
        self.id_for_b = conv_id or a.user_id   # B 看到的 convId
        self.cmd = TTL_CMDS[kind]

    @property
    def keeper(self):
        """有权保持的一方 (client, convId)。"""
        return (self.b, self.id_for_b) if self.kind == "single" else (self.a, self.id_for_a)

    # ── 时长 ──
    def set_ttl(self, sec):
        return self.a.ttl_set(self.kind, self.id_for_a, sec)

    def set_ttl_ok(self, sec):
        ack = self.set_ttl(sec)
        assert ack["errcode"] == NON_ERR, (
            f"{self.kind} 设时长失败 errcode=0x{ack['errcode']:04x}。"
            "0x8226=没有权限:单聊要求 A、B 是好友,普通群要求 A 是群主,社群要求 A 是群主或管理员")
        return ack

    def query_ttl(self):
        key = {"single": "peer_ids", "group": "group_ids", "radio": "radio_ids"}[self.kind]
        code, got = self.http_b.conv_ttl(**{key: [self.id_for_b]})
        assert code == 200, f"查询时长失败 HTTP {code}"
        assert self.id_for_b in got[self.kind], f"没有返回这个会话(B 是成员吗?):{got}"
        return got[self.kind][self.id_for_b]

    def wait_ttl_notice(self, client, sec, exclude=(), timeout=15):
        return client.recv_match(
            self.cmd["notice"], lambda b: proto_min.parse_ttl_notice(self.kind, b),
            lambda n: n["ttl_sec"] == sec and n["notice_id"] not in exclude, timeout)

    # ── 消息 ──
    def send(self, tag, **kw):
        r = self.a.send_ttl_chat(self.kind, self.id_for_a,
                                 f"[selftest] ttl-{tag}-{uuid.uuid4().hex[:6]}", **kw)
        assert r["errcode"] == NON_ERR, f"发送失败 errcode=0x{r['errcode']:04x}"
        return r

    def wait_stored(self, msg_id, match=lambda m: True):
        """等 B 能按 msgId 查到且满足 match,返回 {expire_at, kept};超时返回最后一次的结果。"""
        deadline, last = time.time() + STORE_TIMEOUT, None
        beat = 0
        while time.time() < deadline:
            if time.time() - beat > 20:  # 网关 60 秒没有上行会断开
                self.a.heartbeat()
                self.b.heartbeat()
                beat = time.time()
            last = self.http_b.ttl_by_id(self.kind, self.id_for_b, msg_id)
            if last and match(last):
                return last
            time.sleep(0.6)
        return last

    def send_stored(self, tag, **kw):
        r = self.send(tag, **kw)
        assert self.wait_stored(r["msg_id"]), f"{STORE_TIMEOUT} 秒内按 msgId 查不到刚发的消息"
        return r

    # ── 保持 ──
    def keep(self, msg_id, keep):
        client, conv_id = self.keeper
        return client.msg_keep(self.kind, conv_id, msg_id, keep)

    def wait_keep_notice(self, client, msg_id, kept, exclude=(), timeout=15):
        return client.recv_match(
            self.cmd["keep_notice"], lambda b: proto_min.parse_keep_notice(self.kind, b),
            lambda n: n["msg_id"] == msg_id and n["kept"] == kept and n["notice_id"] not in exclude,
            timeout)


def load_pending():
    if not os.path.exists(PENDING_FILE):
        return []
    with open(PENDING_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_pending(rows):
    with open(PENDING_FILE, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
