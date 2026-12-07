"""会员和客服的完整往返（测试环境黑盒，流程 F1；会写数据）。

会员走 im-gateway 长连接（0x7001～0x7008），客服走 assistant-gateway HTTP（直连或经 bi-api 反代）。
步骤：会员发文字（真密文）→ 客服时间线里解出同样的明文 → 客服回复 → 会员收到 0x7004 并回 0x7003
→ 会员已读 → 客服已读 → 客服结束，会员收到结束语 → 会员再发，进新接待 → 收尾结束新接待。
另有一条门控用例：同一会员开 H5 和低版本 App 两条连接，客服回复后 H5 收到、App 收不到。

需要：
- 会员：CS_MEMBER_WS_URL（或 IM_WS_URL）、CS_MEMBER_HTTP_BASE_URL（或 IM_HTTP_BASE_URL）、
  CS_MEMBER_TOKEN / CS_MEMBER_USER_ID（或 IM_TOKEN / IM_USER_ID）
- 客服：CS_GATEWAY_BASE_URL + CS_INTERNAL_TOKEN + CS_ADMIN_ID，或 CS_BI_BASE_URL + BI_TOKEN；
  这个客服要在线（status=1）且没满，否则会话进待接入或分给别人，用例 skip
- CS_ALLOW_WRITE=1（会建接待、写消息、结束接待）
可选：CS_MEMBER_CLIENT_TYPE（默认 2=H5，不受版本门控）、CS_MEMBER_APP_VERSION、CS_MEMBER_CHANNEL_TYPE、
CS_FLOW_TIMEOUT（等下行的秒数，默认 10）

对应验收：4、5（文字双向收发）、6（seq 连续、未读）、13（结束后新开接待）、19、20（密文链路）；
门控对应 2026-12-03 的门槛（超签和通配 2.31.0、上架 1.5.6）。
"""

import base64
import time
import uuid

import pytest

from cs_test.client import CS_OK, CsMemberClient
from cs_test.member_codec import CS_MSG_TYPE, CS_SENDER_TYPE, CS_SYS_CODE, decode
from cs_test.member_crypto import bi_reply_body
from cs_test.member_ws import NON_ERR, CsWsClient
from cs_test.settings import env, first_env, member_http, member_ws_url

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

AGENT_ONLINE = 1
TAG = "[cs-selftest]"


def _timeout():
    return float(env("CS_FLOW_TIMEOUT") or 10)


def _ok(env_, what):
    if env_.http_status == 404:
        pytest.fail(f"{what}: HTTP 404，该环境没有私人助理路由。{env_!r}")
    assert env_.code == CS_OK, f"{what} 失败: {env_!r}"
    return env_.data


@pytest.fixture(scope="module")
def member(allow_write):
    url, token, uid = member_http()
    ws_url = member_ws_url()
    if not (url and token and uid and ws_url):
        pytest.skip("需要会员 WS 和 HTTP 配置：CS_MEMBER_WS_URL/IM_WS_URL、CS_MEMBER_HTTP_BASE_URL/IM_HTTP_BASE_URL、"
                    "CS_MEMBER_TOKEN/IM_TOKEN、CS_MEMBER_USER_ID/IM_USER_ID")
    http = CsMemberClient(url, token, uid)
    status, key = http.key()
    assert status == 200 and key and key["code"] == 0, f"/cs/v1/key 失败: HTTP {status} {key!r}"
    return {"ws_url": ws_url, "token": token, "uid": int(uid), "key": key}


@pytest.fixture(scope="module")
def agent(bi_client):
    me = _ok(bi_client.me(), "客服 me")
    if me.get("status") != AGENT_ONLINE:
        pytest.skip(f"客服 {me.get('agentId')} 不在线（status={me.get('status')}），会话会进待接入")
    if me.get("activeCount", 0) >= me.get("capacity", 0):
        pytest.skip(f"客服已满（{me.get('activeCount')}/{me.get('capacity')}），会话会进待接入")
    return bi_client


def _connect(member, client_type=None, app_version=None, channel_type=None):
    ct = int(client_type if client_type is not None else (env("CS_MEMBER_CLIENT_TYPE") or 2))
    ver = app_version or first_env("CS_MEMBER_APP_VERSION", "IM_NEW_APP_VERSION") or "9.9.9"
    ch = channel_type if channel_type is not None else (env("CS_MEMBER_CHANNEL_TYPE") or None)
    c = CsWsClient(member["ws_url"], member["uid"], member["token"], ct, _timeout(),
                   app_version=ver, channel_type=int(ch) if ch is not None else None, key=member["key"])
    try:
        c.connect()
    except Exception as e:  # 网络不通时不算用例失败
        pytest.skip(f"会员 WS 连接失败：{e}")
    err = c.login()
    if err != NON_ERR:
        c.close()
        pytest.fail(f"会员登录失败 errcode=0x{err:04x}（token 过期或 client_type={ct} 不对）")
    return c


def _send(ws, text, **kw):
    sent = ws.send_text(text, **kw)
    assert sent["errcode"] == NON_ERR, f"CS_CHAT_ACK errcode=0x{sent['errcode']:04x}"
    assert sent["seq"] > 0, f"ACK 没带 seq: {sent!r}"
    return sent


def _find_session(agent, uid, exclude=None, wait=5.0):
    """在本客服的进行中里找该会员的接待；进了待接入或分给别人则 skip。"""
    deadline = time.time() + wait
    while True:
        for s in _ok(agent.serving(), "进行中列表")["sessions"]:
            if s["userId"] == uid and s["sessionId"] != exclude:
                return s
        if time.time() >= deadline:
            break
        time.sleep(0.5)
    if any(s["userId"] == uid for s in _ok(agent.pending(), "待接入列表")["sessions"]):
        pytest.skip("会话进了待接入（客服不在线或已满），后续步骤需要它在本客服名下")
    pytest.skip("会员的接待不在本客服名下（可能分给了其他在线客服）")


def _end_quietly(agent, session_id):
    try:
        agent.end(session_id)
    except Exception:
        pass


def test_member_agent_round_trip(member, agent):
    uid, key = member["uid"], member["key"]
    ws = _connect(member)
    opened = []
    try:
        # 1. 会员发文字，同一个 clientMsgId 重发拿到同一个 seq（服务端去重）
        text = f"{TAG} 会员 {uuid.uuid4().hex[:8]}"
        sent = _send(ws, text)
        again = _send(ws, text, client_msg_id=sent["client_msg_id"])
        assert again["seq"] == sent["seq"], f"重复 clientMsgId 应返回原 seq：{sent['seq']} vs {again['seq']}"

        sess = _find_session(agent, uid)
        sid = sess["sessionId"]
        opened.append(sid)

        # 2. 密文链路：客服时间线里这条消息解出来是会员发的明文
        msgs = _ok(agent.timeline(uid, limit=20), "时间线")["msgs"]
        mine = [m for m in msgs if m["clientMsgId"] == sent["client_msg_id"]]
        assert len(mine) == 1, f"时间线里应正好有一条 clientMsgId={sent['client_msg_id']}：{len(mine)} 条"
        m = mine[0]
        assert m["seq"] == sent["seq"] and m["senderType"] == CS_SENDER_TYPE["CS_SENDER_USER"]
        plain = decode("BMessage", base64.b64decode(m["body"]))
        assert plain["content"] == text, "客服看到的明文和会员发的不一致（加密链路有问题）"

        # 3. 客服回复，会员收到 0x7004（密文，发送方为私人助理 uid），回 0x7003
        reply_text = f"{TAG} 客服 {uuid.uuid4().hex[:8]}"
        r = _ok(agent.reply(sid, bi_reply_body(reply_text), "cs-selftest-" + uuid.uuid4().hex), "客服回复")
        reply_seq = r["sent"]["seq"]
        assert reply_seq > sent["seq"], f"回复 seq 应大于会员消息 seq：{reply_seq} <= {sent['seq']}"
        d = ws.recv_deliver(match=lambda x: x["seq"] == reply_seq)
        chat = d["chat"]
        assert chat["sFromId"] == key["assistantUid"], f"下行发送方应为私人助理 uid：{chat['sFromId']}"
        assert chat["encrypt"] == 1 and chat["sContent"], "客服回复下行应为密文"
        assert d["contentType"] == CS_MSG_TYPE["CS_TEXT_MSG"] and d["sysCode"] == CS_SYS_CODE["CS_SYS_NONE"]
        assert d["unread"] >= 1, f"下发后会员应有未读：{d['unread']}"
        ws.deliver_ack(d)

        # 4. 会员已读到回复为止
        rack = ws.read(reply_seq)
        assert rack["errcode"] == NON_ERR, f"CS_READ_ACK errcode=0x{rack['errcode']:04x}"
        assert rack["readSeq"] >= reply_seq

        # 5. 客服已读到会员消息为止
        rd = _ok(agent.read_session(sid, sent["seq"]), "客服已读")
        assert rd["readSeq"] >= sent["seq"]

        # 6. 客服结束：会员收到结束语，接待有结束时间
        _ok(agent.end(sid), "客服结束")
        opened.remove(sid)
        end = ws.recv_deliver(match=lambda x: x["sysCode"] == CS_SYS_CODE["CS_SYS_END"])
        assert end["seq"] > reply_seq
        detail = _ok(agent.session_detail(sid), "会话详情")["session"]
        assert detail["endedAt"] > 0, f"结束后应有 endedAt：{detail!r}"

        # 7. 结束后再发一条，进新的接待（验收 13）
        sent2 = _send(ws, f"{TAG} 会员再发 {uuid.uuid4().hex[:8]}")
        assert sent2["seq"] > end["seq"], "新接待里的消息 seq 接着往后排"
        sess2 = _find_session(agent, uid, exclude=sid)
        opened.append(sess2["sessionId"])
        assert sess2["sessionId"] != sid
    finally:
        for s in opened:
            _end_quietly(agent, s)
        ws.close()


def test_old_app_gated_h5_receives(member, agent):
    """同一会员：H5（不门控）收到客服回复，超签渠道 App 2.30.9 收不到（门槛 2.31.0）。"""
    h5 = _connect(member, client_type=2)
    old_app = _connect(member, client_type=0, app_version="2.30.9", channel_type=15)
    sid = None
    try:
        _send(h5, f"{TAG} 门控 {uuid.uuid4().hex[:8]}")
        sid = _find_session(agent, member["uid"])["sessionId"]
        r = _ok(agent.reply(sid, bi_reply_body(f"{TAG} 门控回复"), "cs-selftest-" + uuid.uuid4().hex), "客服回复")
        seq = r["sent"]["seq"]
        h5.recv_deliver(match=lambda x: x["seq"] == seq)
        assert old_app.expect_no_cs(0x7004, timeout=min(_timeout(), 6), match=lambda x: x["seq"] == seq), \
            "App 2.30.9（超签渠道 15）不应收到 0x7004：版本门控没生效，检查 im-gateway 是否已部署 8ff4c71"
    finally:
        if sid:
            _end_quietly(agent, sid)
        h5.close()
        old_app.close()
