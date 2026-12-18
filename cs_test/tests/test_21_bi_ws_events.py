"""客服工作台 WS 的下行事件（测试环境黑盒，会写数据）。

协议见 sync-dm-im assistant-gateway/handler/ws.go、ws_events.go：
- message.new：data {sessionId, msg（同 HTTP 的消息，body 是明文 BMessage 的 Base64）, agentUnread, iconUnread, notify}。
  客服正开着这条会话（focus 帧）时 notify 为 false；已读不随焦点推进，仍要 BI 显式上报（assistant-srv dispatch.go）。
- session.assigned：data {session}；session.ended：data {sessionId, endReason（1 客服结束、2 超时）, iconUnread}。
- status.changed：data {status}，只在状态真的变化时推（assistant-srv agent.go）。

需要：bi 模式（CS_BI_BASE_URL/BI_BASE_URL 或 CS_BI_WS_URL，以及 BI_TOKEN），会员 WS 和 HTTP；客服在线且没满；
CS_ALLOW_WRITE=1。跑的时候别在浏览器里开着这个客服的工作台：焦点按客服记，工作台的心跳会把焦点改回它打开的会话。
状态用例要求客服开始时没有进行中的会话（会先切离线再切回在线），有就跳过。
"""

import base64
import uuid

import pytest

from cs_test.bi_ws import CsBiWsBuffered
from cs_test.flow_helpers import (  # noqa: F401  member、agent 是 fixture
    H5,
    SENDER_USER,
    TAG,
    agent,
    bi_ws_url,
    close_quietly,
    connect_as,
    end_serving_of,
    find_session,
    member,
    ok,
    send,
    timeout,
)
from cs_test.member_codec import decode
from cs_test.multi_member import AGENT_ONLINE, END_BY_AGENT
from cs_test.settings import env

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

AGENT_OFFLINE = 0
QUIET_SEC = 3


@pytest.fixture
def bws(allow_write):
    url, token = bi_ws_url(), env("BI_TOKEN")
    if not url or not token:
        pytest.skip("需要 BI 工作台 WS：CS_BI_WS_URL 或 CS_BI_BASE_URL/BI_BASE_URL，以及 BI_TOKEN")
    c = CsBiWsBuffered(url, token, timeout())
    try:
        c.connect()
    except Exception as e:
        pytest.skip(f"BI 工作台 WS 连接失败：{e}")
    ack = c.login()
    if ack.get("code") != 0:
        c.close()
        pytest.fail(f"BI 工作台 WS 登录失败：{ack!r}")
    yield c
    try:
        c.focus("")
    except Exception:
        pass
    c.close()


def _message_new(bws, sid, seq):
    def hit(f):
        d = f.get("data") or {}
        return (f.get("type") == "message.new" and d.get("sessionId") == sid
                and (d.get("msg") or {}).get("seq") == seq)
    return bws.wait(hit, f"message.new（会话 {sid}，seq {seq}）")["data"]


def test_message_new_and_focus(bws, member, agent):
    """会员发消息：客服 WS 收到 message.new，带明文、未读、notify=true；
    客服 focus 这条会话后，会员再发的 notify=false，未读照常计（已读不随焦点推进）。"""
    uid = member["uid"]
    ws = connect_as(member, H5)
    try:
        # 新接待的第一条消息分发时可能还没分配（分配走 drain，是异步的），那时不推 message.new；
        # 所以先发一条开场消息把接待建好，再看后面这条。
        send(ws, f"{TAG} 工作台推送-开场 {uuid.uuid4().hex[:8]}")
        sid = find_session(agent, uid)["sessionId"]
        text1 = f"{TAG} 工作台推送 {uuid.uuid4().hex[:8]}"
        s1 = send(ws, text1)

        d1 = _message_new(bws, sid, s1["seq"])
        msg = d1["msg"]
        assert msg["senderType"] == SENDER_USER and msg["clientMsgId"] == s1["client_msg_id"]
        assert decode("BMessage", base64.b64decode(msg["body"]))["content"] == text1, "推给客服的明文和会员发的不一致"
        assert d1["notify"] is True, f"客服没打开这条会话时应提示：{d1!r}"
        assert d1["agentUnread"] >= 1

        fa = bws.focus(sid)
        assert fa.get("code") == 0, f"focus 失败：{fa!r}"
        s2 = send(ws, f"{TAG} 打开会话后再发 {uuid.uuid4().hex[:8]}")
        d2 = _message_new(bws, sid, s2["seq"])
        assert d2["notify"] is False, f"客服正开着这条会话时不该提示：{d2!r}"
        assert d2["agentUnread"] >= d1["agentUnread"], "打开会话不会自动已读，未读不该变少"

        assert bws.focus("").get("code") == 0
    finally:
        close_quietly(ws)
        end_serving_of(agent, uid)


def test_session_assigned_and_ended_events(bws, member, agent):
    """会员发消息开新接待：客服 WS 收到 session.assigned；客服结束：收到 session.ended（endReason=1）。"""
    uid = member["uid"]
    end_serving_of(agent, uid)  # 确保下面这条消息开的是新接待
    ws = connect_as(member, H5)
    sid = None
    try:
        send(ws, f"{TAG} 开新接待 {uuid.uuid4().hex[:8]}")
        sid = find_session(agent, uid)["sessionId"]
        a = bws.wait(lambda f: f.get("type") == "session.assigned"
                     and ((f.get("data") or {}).get("session") or {}).get("sessionId") == sid,
                     f"session.assigned（会话 {sid}）")["data"]["session"]
        assert a["userId"] == uid and a["agentId"] == ok(agent.me(), "客服 me")["agentId"]

        ok(agent.end(sid), "客服结束")
        ended, sid = sid, None
        e = bws.event("session.ended", sessionId=ended)["data"]
        assert e["endReason"] == END_BY_AGENT, f"客服结束的 endReason 应为 {END_BY_AGENT}：{e!r}"
    finally:
        close_quietly(ws)
        if sid:
            end_serving_of(agent, uid)


def test_status_changed_events(bws, agent):
    """客服切离线、切回在线：各收到一条 status.changed；状态没变（重复切离线）时不推。"""
    me = ok(agent.me(), "客服 me")
    if me.get("activeCount", 0) > 0:
        pytest.skip(f"客服还有 {me['activeCount']} 条进行中，切离线会被拒（40901），这条用例要求开始时没有进行中")
    try:
        r = ok(agent.set_status(AGENT_OFFLINE), "切离线")
        assert r["status"] == AGENT_OFFLINE
        assert bws.event("status.changed", status=AGENT_OFFLINE)

        ok(agent.set_status(AGENT_OFFLINE), "重复切离线")
        assert bws.none_within(lambda f: f.get("type") == "status.changed", QUIET_SEC), "状态没变不该推 status.changed"

        r = ok(agent.set_status(AGENT_ONLINE), "切回在线")
        assert r["status"] == AGENT_ONLINE
        assert bws.event("status.changed", status=AGENT_ONLINE)
    finally:
        try:
            agent.set_status(AGENT_ONLINE)
        except Exception:
            pass
