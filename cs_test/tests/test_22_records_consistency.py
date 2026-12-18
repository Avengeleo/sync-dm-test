"""会话记录和实际收发一致（测试环境黑盒，会写数据）。

一条接待走完「会员发 → 客服回 → 会员再发 → 客服结束」后，核对三处看到的是同一批消息：
- 会话记录 GET /records?userId=&status=3：这条在列表里，状态、接待人、结束方式、消息数（不含系统提示）都对；
- 会话记录的消息 GET /records/{id}/messages：按 seq 升序，会员和客服的消息明文和发的一致，和客服对话区（timeline）同一段一致；
- 会员 /cs/v1/msg/by_seq：这段 seq 里会员可见的消息，和会话记录里 visibility=1 的那些 msgId 一致。
另核对会话详情 GET /sessions/{id} 的字段。

需要：会员 WS 和 HTTP、客服（同 test_07）；CS_ALLOW_WRITE=1。
"""

import base64
import uuid

import pytest

from cs_test.flow_helpers import (  # noqa: F401  member、agent 是 fixture
    H5,
    SENDER_AGENT,
    SENDER_USER,
    TAG,
    VIS_USER,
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
from cs_test.member_codec import CS_DIRECTION, decode
from cs_test.multi_member import END_BY_AGENT, SESSION_ENDED

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

DEFAULT_GROUP_ID = 1


def _plain(m):
    return decode("BMessage", base64.b64decode(m["body"]))["content"]


def test_ended_session_records_match_conversation(member, agent):
    uid = member["uid"]
    end_serving_of(agent, uid)  # 下面开一条新接待，消息数才是确定的
    ws = connect_as(member, H5)
    sid = None
    try:
        t1 = f"{TAG} 记录-会员1 {uuid.uuid4().hex[:8]}"
        m1 = send(ws, t1)
        sid = find_session(agent, uid)["sessionId"]
        t2 = f"{TAG} 记录-客服 {uuid.uuid4().hex[:8]}"
        r_seq, r_cid = reply_text(agent, sid, t2)
        ws.deliver_ack(ws.recv_deliver(match=lambda x: x["seq"] == r_seq))
        t3 = f"{TAG} 记录-会员2 {uuid.uuid4().hex[:8]}"
        m3 = send(ws, t3)
        ok(agent.end(sid), "客服结束")
        ended, sid = sid, None
        agent_id = ok(agent.me(), "客服 me")["agentId"]

        # 1. 会话记录列表
        rows = ok(agent.records(userId=uid, status=SESSION_ENDED, size=20), "会话记录")["sessions"]
        rec = next((s for s in rows if s["sessionId"] == ended), None)
        assert rec is not None, f"结束后应能在会话记录里按用户查到 {ended}"
        assert rec["status"] == SESSION_ENDED and rec["agentId"] == agent_id
        assert rec["endReason"] == END_BY_AGENT and rec["endedByAgent"] == agent_id, f"结束方式不对：{rec!r}"
        assert rec["msgCount"] == 3, f"消息数应为 3（会员 2 条、客服 1 条，不含系统提示）：{rec['msgCount']}"

        # 2. 会话详情
        d = ok(agent.session_detail(ended), "会话详情")["session"]
        assert d["sessionId"] == ended and d["userId"] == uid and d["status"] == SESSION_ENDED
        assert d["groupId"] == DEFAULT_GROUP_ID and d["lang"], f"组和语言应有值：{d!r}"
        assert d["clientType"] == H5, f"会员从 H5 发起，clientType 应为 {H5}：{d['clientType']}"
        assert 0 < d["createdAt"] <= d["assignedAt"] <= d["endedAt"], f"时间先后不对：{d!r}"
        assert d["lastTalkAt"] >= d["assignedAt"]

        # 3. 会话记录的消息：升序、明文一致
        msgs = ok(agent.record_messages(ended), "会话记录的消息")["msgs"]
        seqs = [m["seq"] for m in msgs]
        assert seqs == sorted(seqs) and len(seqs) == len(set(seqs)), f"应按 seq 升序且不重复：{seqs}"
        assert all(m["sessionId"] == ended for m in msgs)
        talk = [m for m in msgs if m["senderType"] in (SENDER_USER, SENDER_AGENT)]
        got = [(m["seq"], m["senderType"], _plain(m)) for m in talk]
        want = [(m1["seq"], SENDER_USER, t1), (r_seq, SENDER_AGENT, t2), (m3["seq"], SENDER_USER, t3)]
        assert got == want, f"会话记录里的会员、客服消息和实际收发不一致：{got} vs {want}"
        assert next(m for m in talk if m["seq"] == r_seq)["clientMsgId"] == r_cid

        # 4. 和客服对话区同一段一致
        tl = ok(agent.timeline(uid, limit=50), "时间线")["msgs"]
        tl_ids = {m["msgId"] for m in tl if m["sessionId"] == ended}
        rec_ids = {m["msgId"] for m in msgs}
        assert {m["msgId"] for m in talk} <= tl_ids, "对话区里应能看到这条接待的会员和客服消息"
        assert tl_ids <= rec_ids, f"对话区里这条接待的消息都应在会话记录里：多出 {tl_ids - rec_ids}"

        # 5. 和会员拉到的一致（只比会员可见的）
        lo, hi = seqs[0], seqs[-1]
        status, page = member["http"].msg_by_seq(base_seq=lo - 1, count=100,
                                                 direction=CS_DIRECTION["CS_DIRECTION_NEWER"])
        assert status == 200 and page["code"] == 0, f"msg_by_seq 失败：HTTP {status} {page!r}"
        member_ids = {m["msgId"] for m in page["msgs"] if lo <= m["seq"] <= hi}
        visible_ids = {m["msgId"] for m in msgs if m["visibility"] == VIS_USER}
        assert member_ids == visible_ids, (f"会员拉到的和会话记录里会员可见的不一致：只在会员侧 {member_ids - visible_ids}，"
                                           f"只在记录里 {visible_ids - member_ids}")
    finally:
        close_quietly(ws)
        if sid:
            end_serving_of(agent, uid)
