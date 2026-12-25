"""限时消息:发送时打到期时间。前提同 test_30。"""

import time

import pytest

from im_test import proto_min
from im_test.ttl_conv import DAY, load_pending, save_pending

pytestmark = pytest.mark.write


def _deliver(conv, msg_id):
    """B 在线收到的那一帧外层到期字段。"""
    f_id = {"single": 3, "group": 5, "radio": 3}[conv.kind]

    def parse(body):
        got = proto_min.parse_ttl_outer(conv.kind, body)
        got["msg_id"] = proto_min.decode(body).get(f_id, b"").decode()
        return got

    got = conv.b.recv_match(conv.cmd["deliver"], parse, lambda m: m["msg_id"] == msg_id)
    assert got, "B 没有收到在线消息"
    return got


def test_expire_at_everywhere(ttl_conv):
    """ACK、在线下行、按 msgId 查到的到期时间都等于发送时间 + 时长。"""
    ttl_conv.set_ttl_ok(DAY)
    r = ttl_conv.send("day")
    assert abs(r["expire_at"] - (r["send_time"] + DAY * 1000)) <= 2000, f"ACK 到期时间不对:{r}"
    online = _deliver(ttl_conv, r["msg_id"])
    assert (online["expire_at"], online["kept"]) == (r["expire_at"], 0)
    stored = ttl_conv.wait_stored(r["msg_id"])
    assert stored and (stored["expire_at"], stored["kept"]) == (r["expire_at"], 0), f"落库不一致:{stored}"

    save_pending(load_pending() + [{
        "kind": ttl_conv.kind, "conv_id": ttl_conv.id_for_b, "owner": ttl_conv.b.user_id,
        "msg_id": r["msg_id"], "expire_at": r["expire_at"]}])
    print(f"\n[ttl] {ttl_conv.kind} {r['msg_id']} "
          f"{time.strftime('%m-%d %H:%M', time.localtime(r['expire_at'] / 1000))} 到期,之后跑 test_35")


def test_no_ttl_and_no_expire(ttl_conv):
    """会话不限时,或消息带 noExpire=1(如转账、红包),都不打到期时间。"""
    r = ttl_conv.send("plain")
    assert r["expire_at"] == 0, "会话不限时,不应有到期时间"
    ttl_conv.set_ttl_ok(DAY)
    r = ttl_conv.send("noexpire", no_expire=True)
    assert r["expire_at"] == 0, "noExpire=1 不应有到期时间"
    assert ttl_conv.wait_stored(r["msg_id"])["expire_at"] == 0


def test_client_cannot_forge(ttl_conv):
    """客户端自己带 expireAt、kept 上来,服务端要清掉。"""
    r = ttl_conv.send("forge", expire_at=int((time.time() + 7200) * 1000), kept=1)
    assert r["expire_at"] == 0
    stored = ttl_conv.wait_stored(r["msg_id"])
    assert (stored["expire_at"], stored["kept"]) == (0, 0), f"伪造的字段被存下来了:{stored}"


def test_change_ttl_keeps_old_messages(ttl_conv):
    """改时长只影响之后的消息。"""
    ttl_conv.set_ttl_ok(DAY)
    old = ttl_conv.send_stored("before")
    ttl_conv.set_ttl_ok(0)
    assert ttl_conv.send("after")["expire_at"] == 0
    assert ttl_conv.wait_stored(old["msg_id"])["expire_at"] == old["expire_at"]


@pytest.mark.parametrize("ttl_conv", ["single"], indirect=True)
def test_single_two_copies_share_expire(ttl_conv):
    """单聊的对方副本(0x1001)和自己副本(4113)到期时间必须相同,否则一边先消失。"""
    ttl_conv.set_ttl_ok(DAY)
    first = ttl_conv.send("copy")
    time.sleep(3)
    second = ttl_conv.send("copy", msg_id=first["msg_id"], opposite=True)
    assert second["expire_at"] == first["expire_at"]
