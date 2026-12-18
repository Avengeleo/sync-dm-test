"""会员不在线：客服回复后上线拉取；厂商推送的判定（测试环境黑盒，会写数据）。

服务端规则（sync-dm-im assistant-srv/biz/dispatch.go、push.go）：
- 客服回复先下行给会员在线的端，再尝试厂商推送；不在线的端靠 /cs/v1/summary、/cs/v1/msg/by_seq 补齐。
- 推送只看免打扰和 App 是否停在会话页（0x7007），不看在不在线：
  免打扰开着 → assistant_push_total{result="muted"}；App 停在会话页 → on_page；
  其余按推送令牌：sent（写了推送 topic）、no_token、bad_type、error。
- 推送不带正文；会员拿到的消息是按自己端公钥转加密的密文，测试端没有会员私钥，
  这里只核对消息身份（msgId、seq、发送方、类型）和密文非空，正文由客服时间线核对（test_07）。
- 会员拉到的消息只有会员自己发的才带 clientMsgId（assistant-srv send.go 的 csMsgOf），客服回复的是空串，
  所以按客服时间线里这条回复的 msgId 来认（2026-12-18 dev 首跑时按 clientMsgId 认，失败）。

需要：会员 WS 和 HTTP、客服（同 test_07）；CS_ALLOW_WRITE=1。
推送用例另要 CS_METRICS_URL（同 test_16，可填 dev Prometheus 地址），没配就跳过；
经过 Prometheus 时等一个抓取周期（CS_METRICS_LAG_SEC，默认 90 秒）。
"""

import time
import uuid

import pytest

from cs_test.flow_helpers import (  # noqa: F401  member、agent 是 fixture
    APP,
    H5,
    SENDER_AGENT,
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
    summary_of,
)
from cs_test.member_codec import CS_DIRECTION, CS_MSG_TYPE
from cs_test.metrics_scrape import lag_sec, metrics_urls, scrape, total
from cs_test.member_ws import NON_ERR

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

PUSH = "assistant_push_total"
PUSH_OTHER = ("sent", "no_token", "bad_type", "error", "dup", "failed")  # 不是免打扰、不在会话页时的结果


def test_offline_member_pulls_reply(member, agent):
    """会员断开后客服回复：summary 未读加 1、lastMsg 是这条回复；msg_by_seq 往新拉得到它；
    重新上线已读后未读清零。"""
    uid = member["uid"]
    ws = connect_as(member, H5)
    try:
        sent = send(ws, f"{TAG} 离线拉取 {uuid.uuid4().hex[:8]}")
        sid = find_session(agent, uid)["sessionId"]
    finally:
        close_quietly(ws)  # 会员两个端都不在线（本用例没开 App）
    ws = None
    try:
        before = summary_of(member)
        reply_seq, cid = reply_text(agent, sid, f"{TAG} 不在线时的回复 {uuid.uuid4().hex[:8]}")

        s = summary_of(member)
        assert s["unread"] == before["unread"] + 1, f"不在线时收到一条客服回复，未读应加 1：{before['unread']} → {s['unread']}"
        last = s["lastMsg"] or {}
        assert last.get("seq") == reply_seq and last.get("senderType") == SENDER_AGENT, \
            f"summary.lastMsg 应是这条回复：{last!r}"

        status, page = member["http"].msg_by_seq(base_seq=sent["seq"], count=30,
                                                 direction=CS_DIRECTION["CS_DIRECTION_NEWER"])
        assert status == 200 and page["code"] == 0, f"msg_by_seq 失败：HTTP {status} {page!r}"
        got = [m for m in page["msgs"] if m["seq"] == reply_seq]
        assert len(got) == 1, f"往新拉应正好拿到这条回复（seq {reply_seq}）：{[m['seq'] for m in page['msgs']]}"
        m = got[0]
        tl = ok(agent.timeline(uid, limit=20), "时间线")["msgs"]
        mine = [x for x in tl if x["clientMsgId"] == cid]
        assert len(mine) == 1, f"客服时间线里应正好有一条 clientMsgId={cid}：{len(mine)} 条"
        assert m["msgId"] == mine[0]["msgId"], f"会员拉到的和客服发的不是同一条：{m['msgId']} vs {mine[0]['msgId']}"
        assert m["senderType"] == SENDER_AGENT
        assert m["clientMsgId"] == "", "客服回复不该把 BI 的 clientMsgId 给会员（只有会员自己发的才带）"
        assert m["msgType"] == CS_MSG_TYPE["CS_TEXT_MSG"]
        assert (m["cipher"] or {}).get("cipherData"), "拉到的客服回复应带密文"
        assert page["maxSeq"] >= reply_seq

        ws = connect_as(member, H5)
        ack = ws.read(reply_seq)
        assert ack["errcode"] == NON_ERR and ack["unread"] == 0
        assert summary_of(member)["unread"] == 0, "重新上线已读后未读应清零"
    finally:
        close_quietly(ws)
        end_serving_of(agent, uid)


def _push_totals(scraped):
    return {r: total(scraped, PUSH, result=r) for r in ("muted", "on_page") + PUSH_OTHER}


def test_push_result_by_mute_and_focus(member, agent):
    """三条客服回复分别落在：免打扰（muted）、App 停在会话页（on_page）、两者都不是（sent 或 no_token 等）。
    H5 一直在线，只用来确认每条回复已经分发（推送和下行在同一次分发里），不影响推送判定。"""
    if not metrics_urls():
        pytest.skip("推送结果要读 assistant_push_total，需要 CS_METRICS_URL（可填 dev Prometheus 地址）")
    uid = member["uid"]
    mute0 = summary_of(member)["mute"]
    h5 = connect_as(member, H5)
    app = None
    try:
        send(h5, f"{TAG} 推送判定 {uuid.uuid4().hex[:8]}")
        sid = find_session(agent, uid)["sessionId"]
        before = scrape()

        def reply_and_wait(label):
            seq, _ = reply_text(agent, sid, f"{TAG} 推送-{label} {uuid.uuid4().hex[:8]}")
            h5.deliver_ack(h5.recv_deliver(match=lambda x: x["seq"] == seq))
            time.sleep(1)  # 推送在下行之后的同一次分发里，留一点余量再改状态
            return seq

        # 1. 免打扰
        status, r = member["http"].mute(True)
        assert status == 200 and r["code"] == 0 and r["mute"], f"开免打扰失败：{r!r}"
        reply_and_wait("muted")
        status, r = member["http"].mute(False)
        assert status == 200 and r["code"] == 0 and not r["mute"], f"关免打扰失败：{r!r}"

        # 2. App 停在会话页
        app = connect_as(member, APP, skip_on_login_error=True)
        app.focus(True)
        time.sleep(1)
        reply_and_wait("on_page")
        app.focus(False)
        close_quietly(app)
        app = None
        time.sleep(1)

        # 3. 都不是：按推送令牌走
        reply_and_wait("other")

        deadline = time.time() + lag_sec()
        while True:
            now = _push_totals(scrape())
            base = _push_totals(before)
            delta = {k: now[k] - base[k] for k in now}
            other = sum(delta[k] for k in PUSH_OTHER)
            if (delta["muted"] >= 1 and delta["on_page"] >= 1 and other >= 1) or time.time() >= deadline:
                break
            time.sleep(5)
        assert delta["muted"] >= 1, f"免打扰时的回复应记 muted：{delta}"
        assert delta["on_page"] >= 1, f"App 停在会话页时的回复应记 on_page：{delta}"
        assert other >= 1, f"既没免打扰、也不在会话页时应按令牌推送（sent/no_token 等）：{delta}"
    finally:
        try:
            member["http"].mute(mute0)
        except Exception:
            pass
        if app is not None:
            try:
                app.focus(False)
            except Exception:
                pass
        close_quietly(app, h5)
        end_serving_of(agent, uid)
