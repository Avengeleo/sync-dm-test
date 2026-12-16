"""F4：BI 工作台 WS 断线重连后按 seq 补齐（测试环境黑盒，会写数据）。

前端行为（sync-bi-web CsConsole/service/httpService.js 的「往更新补齐」）：WS 断开期间收不到推送；
重连登录成功（resumed）后，从最新一页往前翻 timeline（beforeSeq），直到翻过本地位置。
服务端不重放历史（sync-dm-im/assistant-gateway/service/agent_ws.go：新消费组从最新位置开始）。

本用例验证：
1. 断线期间会员发的两条消息，按上述 HTTP 补齐能全部拿到，seq 与发送时一致，各只出现一次；
2. 补齐后，会员用同一 clientMsgId 重发，返回原 seq、不新增消息；
3. 记录重连后 WS 是否重放了断线期间的推送（只记录，不作为通过条件）。

需要：
- 会员：CS_MEMBER_WS_URL（或 IM_WS_URL）、CS_MEMBER_HTTP_BASE_URL（或 IM_HTTP_BASE_URL）、CS_MEMBER_TOKEN / CS_MEMBER_USER_ID（或 IM_*）
- 客服：CS_BI_BASE_URL 或 BI_BASE_URL（推出 wss://…/admin/cs/ws），或直接设 CS_BI_WS_URL；BI_TOKEN（客服 BI 登录 token）；
  这个客服要在线且没满，否则会话进待接入或分给别人，用例 skip
- CS_ALLOW_WRITE=1（会建接待、写消息，结束时结束自己开的接待）
"""

import base64
import time
import uuid

import pytest

from cs_test.bi_ws import CsBiWsClient
from cs_test.client import CS_OK, CsMemberClient
from cs_test.member_codec import decode
from cs_test.member_ws import NON_ERR, CsWsClient
from cs_test.settings import env, first_env, member_http, member_ws_url

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

AGENT_ONLINE = 1
TAG = "[cs-selftest]"
PAGE_SIZE = 30  # 与前端 CsConsole/constants.js 的 PAGE_SIZE 一致（原写 20，2026-12-16 更正）
MAX_CATCHUP_PAGES = 10  # 与前端 MAX_CATCHUP_PAGES 一致


def _timeout():
    return float(env("CS_FLOW_TIMEOUT") or 10)


def _ok(env_, what):
    if env_.http_status == 404:
        pytest.fail(f"{what}: HTTP 404，该环境没有私人助理路由。{env_!r}")
    assert env_.code == CS_OK, f"{what} 失败: {env_!r}"
    return env_.data


def _bi_ws_url():
    explicit = env("CS_BI_WS_URL")
    if explicit:
        return explicit
    base = (env("CS_BI_BASE_URL") or env("BI_BASE_URL")).rstrip("/")
    if not base:
        return ""
    if base.startswith("https://"):
        base = "wss://" + base[len("https://"):]
    elif base.startswith("http://"):
        base = "ws://" + base[len("http://"):]
    return base + "/admin/cs/ws"


@pytest.fixture(scope="module")
def bi_ws_cfg(allow_write):
    url, token = _bi_ws_url(), env("BI_TOKEN")
    if not url or not token:
        pytest.skip("需要 BI 工作台 WS：CS_BI_WS_URL 或 CS_BI_BASE_URL/BI_BASE_URL，以及 BI_TOKEN")
    return {"url": url, "token": token}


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
    return {"ws_url": ws_url, "token": token, "uid": int(uid), "key": key, "http": http}


@pytest.fixture(scope="module")
def agent(bi_client):
    me = _ok(bi_client.me(), "客服 me")
    if me.get("status") != AGENT_ONLINE:
        pytest.skip(f"客服 {me.get('agentId')} 不在线（status={me.get('status')}），会话会进待接入")
    if me.get("activeCount", 0) >= me.get("capacity", 0):
        pytest.skip(f"客服已满（{me.get('activeCount')}/{me.get('capacity')}），会话会进待接入")
    return bi_client


def _connect(member):
    ver = first_env("CS_MEMBER_APP_VERSION", "IM_NEW_APP_VERSION") or "9.9.9"
    ct = int(env("CS_MEMBER_CLIENT_TYPE") or 2)
    c = CsWsClient(member["ws_url"], member["uid"], member["token"], ct, _timeout(),
                   app_version=ver, key=member["key"])
    try:
        c.connect()
    except Exception as e:
        pytest.skip(f"会员 WS 连接失败：{e}")
    err = c.login()
    if err != NON_ERR:
        c.close()
        pytest.fail(f"会员登录失败 errcode=0x{err:04x}")
    return c


def _send(ws, text, **kw):
    sent = ws.send_text(text, **kw)
    assert sent["errcode"] == NON_ERR, f"CS_CHAT_ACK errcode=0x{sent['errcode']:04x}"
    assert sent["seq"] > 0, f"ACK 没带 seq: {sent!r}"
    return sent


def _find_session(agent, uid, wait=5.0):
    deadline = time.time() + wait
    while True:
        for s in _ok(agent.serving(), "进行中列表")["sessions"]:
            if s["userId"] == uid:
                return s
        if time.time() >= deadline:
            break
        time.sleep(0.5)
    if any(s["userId"] == uid for s in _ok(agent.pending(), "待接入列表")["sessions"]):
        pytest.skip("会话进了待接入（客服不在线或已满），后续步骤需要它在本客服名下")
    pytest.skip("会员的接待不在本客服名下（可能分给了其他在线客服）")


def _timeline_max_seq(agent, uid):
    """前端的 lastSeq：时间线最新一页里最大的 seq。"""
    msgs = _ok(agent.timeline(uid, limit=PAGE_SIZE), "时间线")["msgs"]
    return max((m["seq"] for m in msgs), default=0)


def _catch_up(agent, uid, base_seq):
    """按前端 httpService.js 的「往更新补齐」复刻：从最新一页往前翻，直到翻过 base_seq。"""
    out = []
    before = 0
    for _ in range(MAX_CATCHUP_PAGES):
        page = _ok(agent.timeline(uid, before_seq=before, limit=PAGE_SIZE), "时间线补齐")
        msgs = sorted(page.get("msgs") or [], key=lambda m: m["seq"])
        fresh = [m for m in msgs if m["seq"] > base_seq]
        out = fresh + out
        if not page.get("hasMore") or not msgs or len(fresh) < len(msgs):
            break
        before = msgs[0]["seq"]
    return sorted(out, key=lambda m: m["seq"])


def _end_quietly(agent, session_id):
    try:
        agent.end(session_id)
    except Exception:
        pass


def test_reconnect_gap_fill(member, agent, bi_ws_cfg):
    uid = member["uid"]
    nonce = uuid.uuid4().hex[:8]
    ws_m = _connect(member)
    sid = None
    try:
        # 0. 会员先发一条，保证有进行中的接待
        _send(ws_m, f"{TAG} f4-first {nonce}")
        sid = _find_session(agent, uid)["sessionId"]

        # 1. 工作台 WS 连上并登录成功，然后断开（模拟网络中断）
        bi = CsBiWsClient(bi_ws_cfg["url"], bi_ws_cfg["token"], timeout=_timeout())
        bi.connect()
        ack = bi.login()
        assert ack.get("code") == 0, f"工作台 WS 登录失败: {ack!r}"
        bi.close()

        # 前端在断开前的位置
        local_seq = _timeline_max_seq(agent, uid)
        assert local_seq > 0, "断开前时间线为空"

        # 2. 断线期间会员发两条
        b1_text = f"{TAG} f4-b1 {nonce}"
        b2_text = f"{TAG} f4-b2 {nonce}"
        b1 = _send(ws_m, b1_text)
        b2 = _send(ws_m, b2_text)
        assert local_seq < b1["seq"] < b2["seq"], f"断线期间的 seq 应递增且在本地位置之后: {local_seq} {b1['seq']} {b2['seq']}"

        # 3. 重连登录成功（前端此时收到 resumed，开始补齐）
        bi2 = CsBiWsClient(bi_ws_cfg["url"], bi_ws_cfg["token"], timeout=_timeout())
        bi2.connect()
        ack2 = bi2.login()
        assert ack2.get("code") == 0, f"重连后登录失败: {ack2!r}"
        pushed = bi2.collect(3)
        bi2.close()
        replayed = [f for f in pushed if f.get("type") == "message.new"]
        print(f"[F4] 重连后收到 message.new {len(replayed)} 条（仅记录，不作为通过条件）")

        # 4. 按 seq 补齐：两条都要拿到，seq 和发送时一致，各只出现一次
        got = _catch_up(agent, uid, local_seq)
        seqs = [m["seq"] for m in got]
        assert len(seqs) == len(set(seqs)), f"补齐结果里有重复的 seq：{seqs}"
        by_cid = {m["clientMsgId"]: m for m in got if m["clientMsgId"]}
        for sent, text in ((b1, b1_text), (b2, b2_text)):
            cid = sent["client_msg_id"]
            assert cid in by_cid, f"断线期间的消息 {cid} 没有被补齐"
            m = by_cid[cid]
            assert m["seq"] == sent["seq"], f"补齐的 seq 和发送时不一致：{m['seq']} != {sent['seq']}"
            plain = decode("BMessage", base64.b64decode(m["body"]))
            assert plain["content"] == text, "补齐拿到的明文和会员发的不一致"

        # 5. 同一 clientMsgId 重发：返回原 seq，不新增
        dup = ws_m.send_text(b1_text, client_msg_id=b1["client_msg_id"])
        assert dup["errcode"] == NON_ERR, f"重发 errcode=0x{dup['errcode']:04x}"
        assert dup["seq"] == b1["seq"], f"重发应返回原 seq {b1['seq']}，实际 {dup['seq']}"
        got2 = _catch_up(agent, uid, local_seq)
        assert sum(1 for m in got2 if m["clientMsgId"] == b1["client_msg_id"]) == 1, "重发后 b1 不该出现第二条"
        assert len(got2) == len(got), "重发不该新增消息"
    finally:
        ws_m.close()
        if sid:
            _end_quietly(agent, sid)
