"""限时消息:设置和查询会话时长(单聊、普通群、社群各跑一遍)。

需部署:msg-srv、msg-job、group-srv、group-job、channel-srv、channel-job、channel-pull-server、
http-gateway、im-gateway。
前提:A(IM_USER_ID)、B(IM_USER_ID2)互为好友;IM_TTL_GROUP_ID 和 IM_TTL_CHANNEL_ID 里
A 是群主(社群可以是管理员),B 是普通成员。
"""

import pytest

from im_test.client import ERR_TTL_INVALID_DURATION, ERR_TTL_NO_PERMISSION, NON_ERR
from im_test.ttl_conv import DAY, WEEK

pytestmark = pytest.mark.write


def test_set_notifies_both_and_query(ttl_conv):
    ack = ttl_conv.set_ttl_ok(WEEK)
    assert (ack["conv_id"], ack["ttl_sec"]) == (ttl_conv.id_for_a, WEEK)
    for client, conv_id in ((ttl_conv.b, ttl_conv.id_for_b), (ttl_conv.a, ttl_conv.id_for_a)):
        n = ttl_conv.wait_ttl_notice(client, WEEK)
        assert n, f"{client.user_id} 没有收到限时提示"
        assert n["operator_id"] == ttl_conv.a.user_id
        assert n["conv_id"] == conv_id, "convId 应为收方看到的会话"
        assert n["notice_id"] and n["msg_time"]
    assert ttl_conv.query_ttl() == WEEK


def test_same_value_no_second_notice(ttl_conv):
    ttl_conv.set_ttl_ok(DAY)
    first = ttl_conv.wait_ttl_notice(ttl_conv.b, DAY)
    assert first, "第一次设置应有提示"
    ttl_conv.set_ttl_ok(DAY)
    again = ttl_conv.wait_ttl_notice(ttl_conv.b, DAY, exclude={first["notice_id"]}, timeout=5)
    assert again is None, f"时长没变不应再发提示:{again}"


@pytest.mark.parametrize("sec", [1, 3600, DAY + 1])
def test_invalid_duration(ttl_conv, sec):
    assert ttl_conv.set_ttl(sec)["errcode"] == ERR_TTL_INVALID_DURATION
    assert ttl_conv.query_ttl() == 0, "被拒绝后时长不应改变"


@pytest.mark.parametrize("sec", [DAY, WEEK, 30 * DAY, 90 * DAY])
def test_allowed_durations(ttl_conv, sec):
    ttl_conv.set_ttl_ok(sec)
    assert ttl_conv.query_ttl() == sec


def test_member_cannot_set(ttl_conv):
    if ttl_conv.kind == "single":
        # 单聊双方都能设
        ack = ttl_conv.b.ttl_set("single", ttl_conv.id_for_b, DAY)
        assert ack["errcode"] == NON_ERR
        assert ttl_conv.query_ttl() == DAY
        return
    ack = ttl_conv.b.ttl_set(ttl_conv.kind, ttl_conv.id_for_b, DAY)
    assert ack["errcode"] == ERR_TTL_NO_PERMISSION, "B 应为普通成员,不能设置时长"
    assert ttl_conv.query_ttl() == 0


def test_cannot_set_for_self(logged_in_client):
    ack = logged_in_client.ttl_set("single", logged_in_client.user_id, DAY)
    assert ack["errcode"] == ERR_TTL_NO_PERMISSION


def test_query_unknown_conversations(offline_http_peer):
    """没设过的单聊返回 0;不是成员的群不返回。"""
    code, got = offline_http_peer.conv_ttl(peer_ids=[999999999], group_ids=[999999999],
                                           radio_ids=[999999999])
    assert code == 200
    assert got == {"single": {999999999: 0}, "group": {}, "radio": {}}


def test_query_caps_at_200(offline_http_peer):
    code, got = offline_http_peer.conv_ttl(peer_ids=range(900000001, 900000202))  # 201 个
    assert code == 200
    assert len(got["single"]) == 200
