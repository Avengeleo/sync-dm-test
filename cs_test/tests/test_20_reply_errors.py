"""客服回复、结束和会员发送的错误码（测试环境黑盒，会写数据）。

服务端规则（sync-dm-im assistant-srv/biz/reply.go、end.go、send.go）：
- 客服回复先按 clientMsgId 判重：已经存过的直接返回原来那条（会话结束后也一样），然后才看会话状态：
  已结束 40303、待接入 40304、不是自己接待的 40302。结束接待也是这三个码。
- 文字大小按密文字节限（cs.limit.text_cipher_bytes，样例配置 16384），客服回复、会员发送超了都是 41301。
  「2000 字」只是 bi-web 输入框的限制，服务端不按字数校验。
- 会员发送限流：cs.limit.send_window（默认 10 秒）内最多 send_per_window（默认 20）条，超了 42901。
  客服回复不限流。

需要：会员 WS 和 HTTP、客服（同 test_07）；CS_ALLOW_WRITE=1。
可选：CS_OVERSIZE_BYTES（超长文字的字节数，默认 160000）、CS_SEND_PER_WINDOW（默认 20）、CS_SEND_WINDOW_SEC（默认 10）。
40302、40304 要 dev 上正好有别的客服的进行中会话、或者有待接入的会话，没有就跳过。
"""

import time
import uuid

import pytest

from cs_test.client import CS_OK
from cs_test.flow_helpers import (  # noqa: F401  member、agent 是 fixture
    H5,
    TAG,
    agent,
    close_quietly,
    connect_as,
    end_serving_of,
    find_session,
    member,
    ok,
    reply_text,
    send,
)
from cs_test.member_crypto import bi_reply_body
from cs_test.member_ws import CS_MSG_DELIVER, NON_ERR
from cs_test.multi_member import SESSION_SERVING
from cs_test.settings import env

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

CODE_NOT_CURRENT_AGENT = 40302
CODE_SESSION_ENDED = 40303
CODE_SESSION_PENDING = 40304
CODE_TEXT_TOO_LONG = 41301
CODE_TOO_FREQUENT = 42901


def _oversize():
    return int(env("CS_OVERSIZE_BYTES") or 160000)


def _timeline_has(agent, uid, cid, limit=50):
    msgs = ok(agent.timeline(uid, limit=limit), "时间线")["msgs"]
    return sum(1 for m in msgs if m["clientMsgId"] == cid)


def test_reply_retry_idempotent_and_ended_40303(member, agent):
    """同一 clientMsgId 重发返回原 seq、只存一条、会员只收到一次；结束后新回复 40303、重复结束 40303，
    但用原来的 clientMsgId 重发仍返回原来那条（判重在状态检查之前）。"""
    uid = member["uid"]
    ws = connect_as(member, H5)
    sid = None
    try:
        send(ws, f"{TAG} 回复判重 {uuid.uuid4().hex[:8]}")
        sid = find_session(agent, uid)["sessionId"]

        seq1, cid1 = reply_text(agent, sid, f"{TAG} 客服 {uuid.uuid4().hex[:8]}")
        again, _ = reply_text(agent, sid, "重发时正文不同也按 clientMsgId 判重", client_msg_id=cid1)
        assert again == seq1, f"同一 clientMsgId 重发应返回原 seq：{seq1} vs {again}"
        ws.deliver_ack(ws.recv_deliver(match=lambda x: x["seq"] == seq1))
        assistant = member["key"]["assistantUid"]
        assert ws.expect_no_cs(CS_MSG_DELIVER, timeout=3, match=lambda x: x["chat"]["sFromId"] == assistant
                               and x["sysCode"] == 0 and x["seq"] != seq1), "重发不该再下发一条新的客服消息"
        assert _timeline_has(agent, uid, cid1) == 1, "同一 clientMsgId 只该存一条"

        ok(agent.end(sid), "客服结束")
        ended, sid = sid, None
        late = agent.reply(ended, bi_reply_body(f"{TAG} 结束后再回"), "cs-selftest-" + uuid.uuid4().hex)
        assert late.code == CODE_SESSION_ENDED, f"已结束的会话回复应返回 {CODE_SESSION_ENDED}：{late!r}"
        twice = agent.end(ended)
        assert twice.code == CODE_SESSION_ENDED, f"重复结束应返回 {CODE_SESSION_ENDED}：{twice!r}"
        retry = agent.reply(ended, bi_reply_body("结束后用原 clientMsgId 重发"), cid1)
        assert retry.code == CS_OK and retry.data["sent"]["seq"] == seq1, \
            f"结束后用原 clientMsgId 重发应返回原来那条（seq {seq1}）：{retry!r}"
    finally:
        close_quietly(ws)
        if sid:
            end_serving_of(agent, uid)


def test_reply_text_too_long_41301(member, agent):
    """客服回复的文字超过密文上限：41301，不落库；会话照常可回复。"""
    uid = member["uid"]
    ws = connect_as(member, H5)
    try:
        send(ws, f"{TAG} 回复超长 {uuid.uuid4().hex[:8]}")
        sid = find_session(agent, uid)["sessionId"]
        big_id = "cs-selftest-" + uuid.uuid4().hex
        rej = agent.reply(sid, bi_reply_body("x" * _oversize()), big_id)
        assert rej.code == CODE_TEXT_TOO_LONG, f"超长文字应返回 {CODE_TEXT_TOO_LONG}：{rej!r}"
        assert _timeline_has(agent, uid, big_id) == 0, "被拒绝的回复不该落库"
        seq, _ = reply_text(agent, sid, f"{TAG} 超长被拒后正常回复")
        ws.deliver_ack(ws.recv_deliver(match=lambda x: x["seq"] == seq))
    finally:
        close_quietly(ws)
        end_serving_of(agent, uid)


def test_member_text_too_long_41301(member):
    """会员发的文字超过密文上限：CS_CHAT_ACK 带 41301、没有 seq（校验在建接待之前）。"""
    ws = connect_as(member, H5)
    try:
        sent = ws.send_text("x" * _oversize())
        assert sent["errcode"] == CODE_TEXT_TOO_LONG, f"超长文字应返回 {CODE_TEXT_TOO_LONG}：errcode={sent['errcode']}"
        assert sent["seq"] == 0, f"被拒绝的消息不该有 seq：{sent!r}"
    finally:
        close_quietly(ws)


def test_member_send_rate_limited_42901(member, agent):
    """会员短时间连发超过上限：后面的返回 42901、没有 seq；等过一个窗口后又能发。
    限流是固定窗口（第一次计数时开窗，到期整窗清零），连发前先等一个窗口，让这一轮从新窗口开始。"""
    per = int(env("CS_SEND_PER_WINDOW") or 20)
    window = float(env("CS_SEND_WINDOW_SEC") or 10)
    uid = member["uid"]
    ws = connect_as(member, H5)
    try:
        tag = uuid.uuid4().hex[:8]
        time.sleep(window + 1)  # 前面用例发过的消息可能还在计数窗口里
        results = [ws.send_text(f"{TAG} 限流 {tag} #{i}") for i in range(per + 5)]
        limited = [r for r in results if r["errcode"] == CODE_TOO_FREQUENT]
        others = [r for r in results if r["errcode"] not in (NON_ERR, CODE_TOO_FREQUENT)]
        assert not others, f"只应出现成功或 42901：{[r['errcode'] for r in others]}"
        assert limited, f"{window:g} 秒内连发 {per + 5} 条应有被限流的（上限 {per}）；全部成功说明没限流或上限更大"
        assert all(r["seq"] == 0 for r in limited), "被限流的消息不该有 seq"
        accepted = [r for r in results if r["errcode"] == NON_ERR]
        assert len(accepted) <= per, f"一个窗口内最多 {per} 条：成功了 {len(accepted)} 条"

        time.sleep(window + 1)
        send(ws, f"{TAG} 限流窗口过后 {tag}")
    finally:
        close_quietly(ws)
        end_serving_of(agent, uid)


def test_reply_and_end_other_agents_session_40302(bi_client, allow_write):
    """回复、已读、结束别的客服正在接待的会话：40302，不写入。dev 上没有别人的进行中会话就跳过。"""
    me = ok(bi_client.me(), "客服 me")
    rows = ok(bi_client.records(status=SESSION_SERVING, size=50), "会话记录")["sessions"]
    other = next((s for s in rows if s["agentId"] and s["agentId"] != me["agentId"]), None)
    if other is None:
        pytest.skip("dev 上没有别的客服的进行中会话，造不出 40302")
    sid = other["sessionId"]
    cid = "cs-selftest-" + uuid.uuid4().hex
    r = bi_client.reply(sid, bi_reply_body(f"{TAG} 40302 探测，不应送达"), cid)
    assert r.code == CODE_NOT_CURRENT_AGENT, f"回复别人的会话应返回 {CODE_NOT_CURRENT_AGENT}：{r!r}"
    rd = bi_client.read_session(sid, 1)
    assert rd.code == CODE_NOT_CURRENT_AGENT, f"已读别人的会话应返回 {CODE_NOT_CURRENT_AGENT}：{rd!r}"
    e = bi_client.end(sid)
    assert e.code == CODE_NOT_CURRENT_AGENT, f"结束别人的会话应返回 {CODE_NOT_CURRENT_AGENT}：{e!r}"


def test_reply_and_end_pending_session_40304(bi_client, allow_write):
    """回复、结束待接入的会话：40304。dev 上没有待接入就跳过。"""
    rows = ok(bi_client.pending(), "待接入列表")["sessions"]
    if not rows:
        pytest.skip("dev 上没有待接入的会话，造不出 40304（要所有客服都离线或已满）")
    sid = rows[0]["sessionId"]
    r = bi_client.reply(sid, bi_reply_body(f"{TAG} 40304 探测，不应送达"), "cs-selftest-" + uuid.uuid4().hex)
    assert r.code == CODE_SESSION_PENDING, f"回复待接入的会话应返回 {CODE_SESSION_PENDING}：{r!r}"
    e = bi_client.end(sid)
    assert e.code == CODE_SESSION_PENDING, f"结束待接入的会话应返回 {CODE_SESSION_PENDING}：{e!r}"
