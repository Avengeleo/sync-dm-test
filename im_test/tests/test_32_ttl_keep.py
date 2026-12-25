"""限时消息:保持和取消保持。前提同 test_30。"""

import uuid

import pytest

from im_test.client import (ERR_CHAT_PARAMETER, ERR_TTL_BURN_CANNOT_KEEP, ERR_TTL_MSG_EXPIRED,
                            ERR_TTL_NO_PERMISSION, ERR_TTL_NOT_TTL_MSG, NON_ERR)
from im_test.ttl_conv import DAY

pytestmark = pytest.mark.write


def test_keep_then_cancel(ttl_conv):
    """保持 → 重复保持 → 取消:双方收到事件,库里跟着变,到期时间始终是原来的。"""
    c = ttl_conv
    c.set_ttl_ok(DAY)
    r = c.send_stored("keep")
    msg_id, expire_at = r["msg_id"], r["expire_at"]

    for keep in (1, 0):
        assert c.keep(msg_id, keep)["errcode"] == NON_ERR
        seen = set()
        for client, conv_id in ((c.a, c.id_for_a), (c.b, c.id_for_b)):
            n = c.wait_keep_notice(client, msg_id, kept=keep)
            assert n, f"{client.user_id} 没有收到 kept={keep} 的事件"
            assert (n["expire_at"], n["conv_id"]) == (expire_at, conv_id), f"事件内容不对:{n}"
            assert n["operator_id"] == c.keeper[0].user_id
            seen.add(n["notice_id"])
        stored = c.wait_stored(msg_id, lambda m: m["kept"] == keep)
        assert stored == {**stored, "kept": keep, "expire_at": expire_at}, f"库里不对:{stored}"

        # 重复操作:成功,但不再发事件
        assert c.keep(msg_id, keep)["errcode"] == NON_ERR
        assert c.wait_keep_notice(c.b, msg_id, kept=keep, exclude=seen, timeout=4) is None


def test_keep_rejected(ttl_conv):
    c = ttl_conv
    plain = c.send_stored("plain")
    assert c.keep(plain["msg_id"], 1)["errcode"] == ERR_TTL_NOT_TTL_MSG, "不限时的消息不能保持"
    assert c.keep(uuid.uuid4().hex, 1)["errcode"] == ERR_TTL_MSG_EXPIRED, "不存在的消息"
    assert c.keep(plain["msg_id"], 2)["errcode"] == ERR_CHAT_PARAMETER, "keep 只能是 0 或 1"


@pytest.mark.parametrize("ttl_conv", ["group", "radio"], indirect=True)
def test_member_cannot_keep(ttl_conv):
    c = ttl_conv
    c.set_ttl_ok(DAY)
    r = c.send_stored("member")
    ack = c.b.msg_keep(c.kind, c.id_for_b, r["msg_id"], 1)
    assert ack["errcode"] == ERR_TTL_NO_PERMISSION, "普通成员不能保持"
    assert c.wait_stored(r["msg_id"])["kept"] == 0


@pytest.mark.parametrize("ttl_conv", ["single"], indirect=True)
def test_burn_message_cannot_keep(ttl_conv):
    """阅后即焚(msgType=2)不能保持。"""
    r = ttl_conv.send_stored("burn", msg_type=2)
    assert ttl_conv.keep(r["msg_id"], 1)["errcode"] == ERR_TTL_BURN_CANNOT_KEEP
