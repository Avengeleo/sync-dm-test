"""会员和客服流程用的公共 fixtures 和辅助函数（供 test_11 等文件复用）。

和 test_07、test_09 里的同名函数逻辑一致；新用例优先从这里引入。
"""

import time

import pytest

from cs_test.client import CS_OK, CsMemberClient
from cs_test.member_ws import NON_ERR, CsWsClient
from cs_test.settings import env, first_env, member_http, member_ws_url

AGENT_ONLINE = 1
TAG = "[cs-selftest]"


def timeout():
    return float(env("CS_FLOW_TIMEOUT") or 10)


def ok(env_, what):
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
    return {"ws_url": ws_url, "token": token, "uid": int(uid), "key": key, "http": http}


@pytest.fixture(scope="module")
def agent(bi_client):
    me = ok(bi_client.me(), "客服 me")
    if me.get("status") != AGENT_ONLINE:
        pytest.skip(f"客服 {me.get('agentId')} 不在线（status={me.get('status')}），会话会进待接入")
    if me.get("activeCount", 0) >= me.get("capacity", 0):
        pytest.skip(f"客服已满（{me.get('activeCount')}/{me.get('capacity')}），会话会进待接入")
    return bi_client


def connect(member):
    ver = first_env("CS_MEMBER_APP_VERSION", "IM_NEW_APP_VERSION") or "9.9.9"
    ct = int(env("CS_MEMBER_CLIENT_TYPE") or 2)
    c = CsWsClient(member["ws_url"], member["uid"], member["token"], ct, timeout(),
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


def send(ws, text, **kw):
    sent = ws.send_text(text, **kw)
    assert sent["errcode"] == NON_ERR, f"CS_CHAT_ACK errcode=0x{sent['errcode']:04x}"
    assert sent["seq"] > 0, f"ACK 没带 seq: {sent!r}"
    return sent


def find_session(agent, uid, wait=5.0):
    """在本客服的进行中里找该会员的接待；进了待接入或分给别人则 skip。"""
    deadline = time.time() + wait
    while True:
        for s in ok(agent.serving(), "进行中列表")["sessions"]:
            if s["userId"] == uid:
                return s
        if time.time() >= deadline:
            break
        time.sleep(0.5)
    if any(s["userId"] == uid for s in ok(agent.pending(), "待接入列表")["sessions"]):
        pytest.skip("会话进了待接入（客服不在线或已满），后续步骤需要它在本客服名下")
    pytest.skip("会员的接待不在本客服名下（可能分给了其他在线客服）")


def end_quietly(agent, session_id):
    try:
        agent.end(session_id)
    except Exception:
        pass


# ── 2026-12-18 补：全链路用例（test_18～test_22）共用 ──

import uuid  # noqa: E402

from cs_test.member_crypto import bi_reply_body  # noqa: E402

APP = 0  # 会员 App 的 client_type（受版本门控，默认用 9.9.9 登录）
H5 = 2   # 会员 H5（不门控）
SENDER_USER, SENDER_AGENT, SENDER_SYSTEM = 1, 2, 3
VIS_USER = 1


def connect_as(member, client_type, app_version=None, skip_on_login_error=False):
    """按指定端连会员长连接。同一会员 App、H5 各一条连接可以同时在线（服务端按端下发）。
    skip_on_login_error 为真时登录失败只跳过（例如这个 token 不能登 App 端）。"""
    ver = app_version or first_env("CS_MEMBER_APP_VERSION", "IM_NEW_APP_VERSION") or "9.9.9"
    ch = env("CS_MEMBER_CHANNEL_TYPE")
    c = CsWsClient(member["ws_url"], member["uid"], member["token"], client_type, timeout(),
                   app_version=ver, channel_type=int(ch) if ch else None, key=member["key"])
    try:
        c.connect()
    except Exception as e:
        pytest.skip(f"会员 WS 连接失败：{e}")
    err = c.login()
    if err != NON_ERR:
        c.close()
        msg = f"会员以 client_type={client_type} 登录失败 errcode=0x{err:04x}"
        if skip_on_login_error:
            pytest.skip(msg)
        pytest.fail(msg)
    return c


def close_quietly(*conns):
    for c in conns:
        try:
            if c is not None:
                c.close()
        except Exception:
            pass


def summary_of(member):
    """会员 /cs/v1/summary，断言成功后返回解出的 CsSummaryResp。"""
    status, s = member["http"].summary()
    assert status == 200 and s is not None and s["code"] == 0, \
        f"/cs/v1/summary 失败: HTTP {status} code={s['code'] if s else None}"
    return s


def serving_ids(agent, uid):
    """本客服名下这位会员进行中的接待 ID。"""
    return [s["sessionId"] for s in ok(agent.serving(), "进行中列表")["sessions"] if s["userId"] == uid]


def end_serving_of(agent, uid):
    """收尾：结束本客服名下这位会员所有进行中的接待，出错不抛。"""
    try:
        for sid in serving_ids(agent, uid):
            end_quietly(agent, sid)
    except Exception:
        pass


def reply_text(agent, session_id, text, client_msg_id=None):
    """客服回复一条文字，返回 (seq, clientMsgId)。"""
    cid = client_msg_id or "cs-selftest-" + uuid.uuid4().hex
    r = ok(agent.reply(session_id, bi_reply_body(text), cid), "客服回复")
    return r["sent"]["seq"], cid


def bi_ws_url():
    """客服工作台 WS 地址：CS_BI_WS_URL 优先，否则由 CS_BI_BASE_URL / BI_BASE_URL 推出 …/admin/cs/ws。"""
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
