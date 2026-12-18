"""会员多端（同一账号 App、H5 各开一条长连接）：消息同步、已读同步（测试环境黑盒，会写数据）。

服务端规则（sync-dm-im assistant-srv/biz/member.go、history.go）：
- 会员自己发的消息只下发给另一个端（发送端已经有了）；客服回复、系统提示两个端都发。
- 会员已读（0x7005）账号级：readSeq 只增不减、不超过已分配的最大 seq；回 0x7006，
  并把新的已读位置和未读数用 0x7008 推给另一个端（不推给上报的那一端）。
- 未读只计客服人员的回复（欢迎语、结束语、会员自己发的都不计）。

需要：会员 WS 和 HTTP（同 test_07）；这个 token 要能同时登 App（client_type=0）和 H5（2）。
App 默认用 9.9.9 登录，过版本门控；登不上 App 时跳过。
客服：同 test_07，要在线且没满（回复要用到）。CS_ALLOW_WRITE=1。
"""

import uuid

import pytest

from cs_test.flow_helpers import (  # noqa: F401  member、agent 是 fixture
    APP,
    H5,
    TAG,
    agent,
    close_quietly,
    connect_as,
    end_serving_of,
    find_session,
    member,
    reply_text,
    send,
    summary_of,
)
from cs_test.member_codec import CS_CHAT_MSG_TYPE, CS_MSG_TYPE, CS_SYS_CODE, decode
from cs_test.member_ws import CS_MSG_DELIVER, CS_UNREAD_DELIVER, NON_ERR

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

QUIET_SEC = 3  # 断言「收不到」时等多久


def test_own_message_synced_to_other_device(member, agent):
    """App 发的消息，H5 收到同一条（同 seq、同 msgId、发送方是会员本人、密文）；App 自己不会再收到一遍。"""
    uid = member["uid"]
    h5 = connect_as(member, H5)
    app = None
    try:
        app = connect_as(member, APP, skip_on_login_error=True)
        sent = send(app, f"{TAG} 多端同步 {uuid.uuid4().hex[:8]}")
        seq = sent["seq"]

        d = h5.recv_deliver(match=lambda x: x["seq"] == seq)
        chat = d["chat"]
        assert chat["sFromId"] == uid, f"本人其他端发的消息，发送方应为会员本人 {uid}：{chat['sFromId']}"
        assert chat["sMsgId"] == sent["client_msg_id"], "同步到另一端的消息 ID 应等于发送端的 clientMsgId"
        assert chat["encrypt"] == 1 and chat["sContent"], "同步到另一端的会员消息应为密文（按 H5 的公钥转加密）"
        assert chat["msgType"] == CS_CHAT_MSG_TYPE
        assert d["contentType"] == CS_MSG_TYPE["CS_TEXT_MSG"] and d["sysCode"] == CS_SYS_CODE["CS_SYS_NONE"]
        h5.deliver_ack(d)

        assert app.expect_no_cs(CS_MSG_DELIVER, timeout=QUIET_SEC, match=lambda x: x["seq"] == seq), \
            "发送端不该再收到自己这条消息的 0x7004"
    finally:
        close_quietly(app, h5)
        end_serving_of(agent, uid)


def test_read_syncs_unread_to_other_device(member, agent):
    """App 上报已读：0x7006 带实际已读位置和未读 0；H5 收到 0x7008；App 自己不收 0x7008；summary 同步。
    再报更小的位置不回退，报超过最大 seq 的按最大 seq 算。"""
    uid = member["uid"]
    h5 = connect_as(member, H5)
    app = None
    try:
        app = connect_as(member, APP, skip_on_login_error=True)
        sent = send(h5, f"{TAG} 多端已读 {uuid.uuid4().hex[:8]}")
        sid = find_session(agent, uid)["sessionId"]

        reply_seq, _ = reply_text(agent, sid, f"{TAG} 客服 {uuid.uuid4().hex[:8]}")
        assert reply_seq > sent["seq"]
        for ws in (app, h5):  # 客服回复两个端都收到
            ws.deliver_ack(ws.recv_deliver(match=lambda x: x["seq"] == reply_seq))
        assert summary_of(member)["unread"] >= 1, "客服回复后会员应有未读"

        ack = app.read(reply_seq)
        assert ack["errcode"] == NON_ERR, f"CS_READ_ACK errcode=0x{ack['errcode']:04x}"
        assert ack["readSeq"] >= reply_seq and ack["unread"] == 0, f"已读到回复后应无未读：{ack!r}"

        sync = decode("CsUnreadDeliver",
                      h5.recv_cs(CS_UNREAD_DELIVER, match=lambda x: x["readSeq"] >= reply_seq))
        assert sync["readSeq"] == ack["readSeq"] and sync["unread"] == 0, \
            f"另一端收到的已读同步应和 0x7006 一致：{sync!r} vs {ack!r}"
        assert app.expect_no_cs(CS_UNREAD_DELIVER, timeout=QUIET_SEC), "上报已读的那一端不该收到 0x7008"

        s = summary_of(member)
        assert s["unread"] == 0 and s["readSeq"] == ack["readSeq"], f"summary 应同步已读：{s!r}"

        # 只增不减：报更小的位置，已读位置不变
        back = app.read(max(1, sent["seq"] - 1))
        assert back["errcode"] == NON_ERR and back["readSeq"] == ack["readSeq"], \
            f"已读位置不该回退：先 {ack['readSeq']}，再报 {sent['seq'] - 1} 后为 {back['readSeq']}"

        # 不超过已分配的最大 seq（前后各取一次最大 seq，中间有新消息也不误判）
        status, page = member["http"].msg_by_seq(base_seq=0, count=1)
        assert status == 200 and page["code"] == 0
        over = app.read(page["maxSeq"] + 1000)
        status, after = member["http"].msg_by_seq(base_seq=0, count=1)
        assert status == 200 and after["code"] == 0
        assert over["errcode"] == NON_ERR and page["maxSeq"] <= over["readSeq"] <= after["maxSeq"], \
            f"报超了应按最大 seq 算（{page['maxSeq']}～{after['maxSeq']}）：{over['readSeq']}"
    finally:
        close_quietly(app, h5)
        end_serving_of(agent, uid)
