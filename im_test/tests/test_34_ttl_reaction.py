"""限时消息:心情回应跟着原消息一起到期。前提同 test_30。"""

import pytest

from im_test import proto_min
from im_test.client import NON_ERR
from im_test.ttl_conv import DAY

pytestmark = pytest.mark.write


@pytest.mark.parametrize("ttl_sec", [DAY, 0], ids=["ttl", "plain"])
def test_reaction_expires_with_parent(ttl_conv, ttl_sec):
    c = ttl_conv
    c.set_ttl_ok(ttl_sec)
    parent = c.send_stored("parent")
    # 单聊由 B 回应 A 的消息(服务端查回应者自己那份副本);群和社群由 A 回应、B 收
    if c.kind == "single":
        r, receiver = c.b.send_reaction(to_id=c.a.user_id, parent_msg_id=parent["msg_id"]), c.a
    elif c.kind == "group":
        r, receiver = c.a.send_group_reaction(c.id_for_a, parent_msg_id=parent["msg_id"]), c.b
    else:
        r, receiver = c.a.send_channel_reaction(c.id_for_a, parent_msg_id=parent["msg_id"]), c.b
    assert r["errcode"] == NON_ERR, f"回应失败 errcode=0x{r['errcode']:04x}"

    f_parent = {"single": 12, "group": 13, "radio": 13}[c.kind]

    def parse(body):
        got = proto_min.parse_ttl_outer(c.kind, body)
        got["parent"] = proto_min.decode(body).get(f_parent, b"").decode()
        return got

    got = receiver.recv_match(c.cmd["reaction_deliver"], parse,
                              lambda m: m["parent"] == parent["msg_id"])
    assert got, "没有收到回应"
    assert got["expire_at"] == parent["expire_at"]
