"""会员和客服的完整往返（测试环境黑盒，流程 F1；会写数据）。

会员走 im-gateway 长连接（0x7001～0x7008），客服走 assistant-gateway HTTP（直连或经 bi-api 反代）。
步骤：会员发文字（真密文）→ 客服时间线里解出同样的明文 → 客服回复 → 会员收到 0x7004 并回 0x7003
→ 会员已读 → 客服已读 → 客服结束，会员收到结束语 → 会员再发，进新接待 → 收尾结束新接待。
另有门控用例：同一会员开着 H5，App 依次用门槛两侧的版本登录，客服回复（0x7004）和客服已读回执（0x7009）
H5 都收到，App 达到门槛的收到、没达到的收不到。

需要：
- 会员：CS_MEMBER_WS_URL（或 IM_WS_URL）、CS_MEMBER_HTTP_BASE_URL（或 IM_HTTP_BASE_URL）、
  CS_MEMBER_TOKEN / CS_MEMBER_USER_ID（或 IM_TOKEN / IM_USER_ID）
- 客服：CS_GATEWAY_BASE_URL + CS_INTERNAL_TOKEN + CS_ADMIN_ID，或 CS_BI_BASE_URL + BI_TOKEN；
  这个客服要在线（status=1）且没满，否则会话进待接入或分给别人，用例 skip
- CS_ALLOW_WRITE=1（会建接待、写消息、结束接待）
可选：CS_MEMBER_CLIENT_TYPE（默认 2=H5，不受版本门控）、CS_MEMBER_APP_VERSION、CS_MEMBER_CHANNEL_TYPE、
CS_FLOW_TIMEOUT（等下行的秒数，默认 10）

另有附件往返（图片、文件、语音）：服务端不参与上传，附件地址和文件密钥在加密的 BMessage 里，
所以这里不真的上传对象存储，消息体里的地址指向 `cs-selftest.invalid`（见 cs_test/member_crypto.py 的
sample_attachment）。验证的是服务端对三种类型正文的存储、转发、类型标记和大小上限。

对应验收：4、5（文字和附件双向收发）、6（seq 连续、未读）、13（结束后新开接待）、19、20（密文链路）；
门控对应 2026-12-14 的门槛（超签和通配 2.32.0、上架 1.5.6）。
附件用例的可选配置：CS_OVERSIZE_BYTES（超限用例里的超大字段字节数，默认 160000，要大于
cs.limit.text_cipher_bytes + cs.limit.thumb_bytes，默认两者合计 81920）。
"""

import base64
import os
import time
import uuid

import pytest

from cs_test.client import CS_OK, CsMemberClient
from cs_test.member_codec import (
    BM_CONTENT_TYPE,
    CS_CHAT_MSG_TYPE,
    CS_MSG_TYPE,
    CS_SENDER_TYPE,
    CS_SYS_CODE,
    decode,
)
from cs_test.member_crypto import (
    ATTACH_KINDS,
    CS_MSG_TYPE_OF,
    bi_reply_body,
    bi_reply_body_of,
    sample_attachment,
)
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
    return {"ws_url": ws_url, "token": token, "uid": int(uid), "key": key, "http": http}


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
        assert chat["msgType"] == CS_CHAT_MSG_TYPE, f"下行 MESChat.msgType 应固定为 {CS_CHAT_MSG_TYPE}：{chat['msgType']}"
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


# 门槛两侧的样本：(渠道, App 版本, 能否收到)。门槛以 sync-dm-im im-common/gate 为准
# （2026-12-14 起超签和通配 2.32.0、上架 1.5.6）。渠道 15 是超签（不在上架列表里，按通配），渠道 1 是 iOS 上架。
# 2.31.9 卡的是 12-14 的新门槛：环境还是旧门槛 2.31.0 时它能收到，用例失败（2026-12-16 一期代码审计 P2）。
CHANNEL_OVERSIGN, CHANNEL_IOS_LISTING = 15, 1
GATE_SAMPLES = [
    (CHANNEL_OVERSIGN, "2.31.9", False),
    (CHANNEL_OVERSIGN, "2.32.0", True),
    (CHANNEL_IOS_LISTING, "1.5.5", False),
    (CHANNEL_IOS_LISTING, "1.5.6", True),
]
GATE_DEPLOY_HINT = "检查 im-gateway 是否已部署含 sync-dm-im 0f89026（超签门槛 2.32.0）的版本"


def _expect_app(app, cmd, ver, ch, want, match):
    """App 达到门槛时应收到 cmd，没达到时收不到。"""
    if want:
        try:
            app.recv_cs(cmd, match=match)
        except TimeoutError:
            pytest.fail(f"App {ver}（渠道 {ch}）达到门槛，应收到 0x{cmd:04x}：{GATE_DEPLOY_HINT}")
    else:
        assert app.expect_no_cs(cmd, timeout=min(_timeout(), 6), match=match), \
            f"App {ver}（渠道 {ch}）没达到门槛，不应收到 0x{cmd:04x}：{GATE_DEPLOY_HINT}"


def test_app_gate_boundaries_0x7004(member, agent):
    """同一会员：H5（不门控）收到每条客服回复；App 依次用门槛两侧的版本登录（同一账号 App 只能连一条，
    一个版本连完再连下一个），达到门槛的收到 0x7004，没达到的收不到。"""
    from cs_test.member_ws import CS_MSG_DELIVER

    h5 = _connect(member, client_type=2)
    sid = None
    try:
        _send(h5, f"{TAG} 门控 {uuid.uuid4().hex[:8]}")
        sid = _find_session(agent, member["uid"])["sessionId"]
        for ch, ver, want in GATE_SAMPLES:
            app = _connect(member, client_type=0, app_version=ver, channel_type=ch)
            try:
                r = _ok(agent.reply(sid, bi_reply_body(f"{TAG} 门控回复 {ch}/{ver}"), "cs-selftest-" + uuid.uuid4().hex),
                        "客服回复")
                seq = r["sent"]["seq"]
                h5.recv_deliver(match=lambda x, seq=seq: x["seq"] == seq)
                _expect_app(app, CS_MSG_DELIVER, ver, ch, want, match=lambda x, seq=seq: x["seq"] == seq)
            finally:
                app.close()
    finally:
        if sid:
            _end_quietly(agent, sid)
        h5.close()


def test_app_gate_peer_read_0x7009(member, agent):
    """客服已读回执 0x7009 同样门控：客服每次上报已读，H5 都收到；App 超签 2.31.9 收不到、2.32.0 收到。

    已读回执只在会员维度的已读位置实际前移时才推，所以每个样本先让会员发一条新消息，客服再报已读到这条。
    跑的时候别在 BI 工作台打开这位会员的会话（同 test_agent_read_receipt_0x7009）。
    """
    from cs_test.member_ws import CS_PEER_READ_DELIVER

    h5 = _connect(member, client_type=2)
    sid = None
    try:
        for ch, ver, want in [x for x in GATE_SAMPLES if x[0] == CHANNEL_OVERSIGN]:
            app = _connect(member, client_type=0, app_version=ver, channel_type=ch)
            try:
                sent = _send(h5, f"{TAG} 门控已读 {ch}/{ver} {uuid.uuid4().hex[:8]}")
                sid = sid or _find_session(agent, member["uid"])["sessionId"]
                _ok(agent.read_session(sid, sent["seq"]), "客服已读")
                reached = lambda x, seq=sent["seq"]: x["readSeq"] >= seq  # noqa: E731
                try:
                    h5.recv_cs(CS_PEER_READ_DELIVER, match=reached)
                except TimeoutError:
                    pytest.fail("客服已读后 H5 没收到 0x7009：先看 test_agent_read_receipt_0x7009 是否通过")
                _expect_app(app, CS_PEER_READ_DELIVER, ver, ch, want, match=reached)
            finally:
                app.close()
    finally:
        if sid:
            _end_quietly(agent, sid)
        h5.close()


# ── 附件：图片、文件、语音 ──

CODE_PARAM_INVALID = 40001   # assistantsrv CodeParamInvalid：文件、语音正文超过兜底上限；视频正文超过图片同档上限
CODE_IMAGE_TOO_LARGE = 41302  # assistantsrv CodeImageTooLarge：图片正文（含内嵌缩略图）超限
THUMB_DATA_MAX = 32 * 1024    # 客户端开发指南：一档内嵌缩略图 ≤ 32KB，用最大值测正常发送
VIDEO_POSTER_MAX = 24 * 1024  # 单聊视频封面（内嵌 thumbData）≤ 24KB（H5 SDK），按文件的 16KB 兜底会被误拒


def _oversized(kind):
    """造一条正文超限的附件消息，返回 (BMessage 字段, 期望的错误码)。

    图片：内嵌缩略图超过 cs.limit.text_cipher_bytes + thumb_bytes（默认合计 80KB）→ 41302。
    视频：上限同图片（封面内嵌），超了 → 40001（2026-12-11）。
    文件、语音：正文只做兜底（cs.limit.text_cipher_bytes，默认 16KB）→ 40001。
    """
    n = int(env("CS_OVERSIZE_BYTES") or 160000)
    bm, _ = sample_attachment(kind)
    if kind == "image":
        bm["thumbData"] = os.urandom(n)
        return bm, CODE_IMAGE_TOO_LARGE
    if kind == "video":
        bm["thumbData"] = os.urandom(n)
        return bm, CODE_PARAM_INVALID
    bm["content"] = "x" * n
    return bm, CODE_PARAM_INVALID


def _same_fields(got, want, what):
    """want 里的每个字段，解出来都必须原样一致（地址、密钥、文件名、大小、缩略图等服务端都不能改）。"""
    for k, v in want.items():
        assert got[k] == v, f"{what} 的 {k} 不一致：{got[k]!r} != {v!r}"


@pytest.mark.parametrize("kind", ATTACH_KINDS)
def test_attachment_round_trip(member, agent, kind):
    """会员发附件 → 客服时间线原样解出 → 客服回复附件 → 会员收到密文，历史里类型一致 → 超限回复被拒。

    不真的上传对象存储：地址是 cs-selftest.invalid，服务端本来就看不到也不碰附件文件。
    """
    uid, key = member["uid"], member["key"]
    thumb = {"image": THUMB_DATA_MAX, "video": VIDEO_POSTER_MAX}.get(kind, 0)
    ws = _connect(member)
    sid = None
    try:
        # 1. 会员发附件；同一个 clientMsgId 重发拿到同一个 seq（附件已传、CS_CHAT 失败时重发复用原地址）
        up, _ = sample_attachment(kind, thumb_bytes=thumb)
        sent = ws.send_attachment(kind, up)
        assert sent["errcode"] == NON_ERR, f"{kind} CS_CHAT_ACK errcode={sent['errcode']}（0x{sent['errcode']:04x}）"
        assert sent["seq"] > 0, f"ACK 没带 seq: {sent!r}"
        again = ws.send_attachment(kind, up, client_msg_id=sent["client_msg_id"])
        assert again["seq"] == sent["seq"], f"重复 clientMsgId 应返回原 seq：{sent['seq']} vs {again['seq']}"
        sid = _find_session(agent, uid)["sessionId"]

        # 2. 客服时间线：类型标记对，解出的 BMessage 和会员发的一致；同一条只有一份
        msgs = _ok(agent.timeline(uid, limit=30), "时间线")["msgs"]
        mine = [m for m in msgs if m["clientMsgId"] == sent["client_msg_id"]]
        assert len(mine) == 1, f"时间线里应正好有一条 clientMsgId={sent['client_msg_id']}：{len(mine)} 条"
        m = mine[0]
        assert m["seq"] == sent["seq"] and m["senderType"] == CS_SENDER_TYPE["CS_SENDER_USER"]
        assert m["msgType"] == CS_MSG_TYPE_OF[kind], f"msgType 应为 {CS_MSG_TYPE_OF[kind]}：{m['msgType']}"
        got = decode("BMessage", base64.b64decode(m["body"]))
        assert got["contentType"] == BM_CONTENT_TYPE[kind], "明文里文件的 contentType 是 11、视频是 3，其余同 CsMsgType"
        _same_fields(got, up, f"会员{kind}")

        # 3. 客服回复附件：返回的消息类型对，会员收到 0x7004
        down, _ = sample_attachment(kind, thumb_bytes=thumb)
        r = _ok(agent.reply(sid, bi_reply_body_of(down), "cs-selftest-" + uuid.uuid4().hex,
                            msg_type=CS_MSG_TYPE_OF[kind]), f"客服回复{kind}")
        reply_seq = r["sent"]["seq"]
        assert r["sent"]["msgType"] == CS_MSG_TYPE_OF[kind]
        assert reply_seq > sent["seq"]
        d = ws.recv_deliver(match=lambda x: x["seq"] == reply_seq)
        chat = d["chat"]
        assert d["contentType"] == CS_MSG_TYPE_OF[kind], f"下行 contentType 应为 {CS_MSG_TYPE_OF[kind]}：{d['contentType']}"
        assert d["sysCode"] == CS_SYS_CODE["CS_SYS_NONE"]
        assert chat["sFromId"] == key["assistantUid"] and chat["encrypt"] == 1 and chat["sContent"]
        assert chat["msgType"] == CS_CHAT_MSG_TYPE, f"下行 MESChat.msgType 应固定为 {CS_CHAT_MSG_TYPE}：{chat['msgType']}"
        # 密文里不能出现明文的地址和文件密钥（验收 19、20 的下行方向）
        assert down["url"].encode() not in chat["sContent"] and down["teaKey"] not in chat["sContent"], \
            "下行正文里出现了明文地址或文件密钥，加密没生效"
        ws.deliver_ack(d)
        rack = ws.read(reply_seq)
        assert rack["errcode"] == NON_ERR and rack["readSeq"] >= reply_seq

        # 4. 客服时间线里回复也能解出原样的 BMessage
        msgs = _ok(agent.timeline(uid, limit=30), "时间线")["msgs"]
        rep = [x for x in msgs if x["seq"] == reply_seq]
        assert len(rep) == 1 and rep[0]["msgType"] == CS_MSG_TYPE_OF[kind]
        _same_fields(decode("BMessage", base64.b64decode(rep[0]["body"])), down, f"客服{kind}")

        # 5. 会员历史（/cs/v1/msg/by_seq）：两条附件的类型对、只有密文，没有明文地址
        status, page = member["http"].msg_by_seq(base_seq=0, count=30, direction=1)
        assert status == 200 and page["code"] == 0, f"by_seq 失败: HTTP {status} {page!r}"
        by_seq = {x["seq"]: x for x in page["msgs"]}
        for seq, want_sender in ((sent["seq"], CS_SENDER_TYPE["CS_SENDER_USER"]),
                                 (reply_seq, CS_SENDER_TYPE["CS_SENDER_ASSISTANT"])):
            h = by_seq.get(seq)
            assert h is not None, f"历史里没有 seq={seq} 的消息：{sorted(by_seq)}"
            assert h["msgType"] == CS_MSG_TYPE_OF[kind] and h["senderType"] == want_sender
            assert h["cipher"] and h["cipher"]["cipherData"], "历史里应只有密文"
            assert up["url"].encode() not in h["cipher"]["cipherData"]
            assert down["url"].encode() not in h["cipher"]["cipherData"]

        # 6. 客服回复超限：被拒绝，不产生消息
        big, want_code = _oversized(kind)
        big_id = "cs-selftest-" + uuid.uuid4().hex
        rej = agent.reply(sid, bi_reply_body_of(big), big_id, msg_type=CS_MSG_TYPE_OF[kind])
        assert rej.code == want_code, f"超限回复应返回 {want_code}：{rej!r}"
        msgs = _ok(agent.timeline(uid, limit=30), "时间线")["msgs"]
        assert not any(x["clientMsgId"] == big_id for x in msgs), "超限回复被拒绝后不该落库"

        _ok(agent.end(sid), "客服结束")
        sid = None
    finally:
        if sid:
            _end_quietly(agent, sid)
        ws.close()


@pytest.mark.parametrize("kind", ATTACH_KINDS)
def test_member_oversized_attachment_rejected(member, kind):
    """会员发的附件正文超限：CS_CHAT_ACK 带业务码、没有 seq。校验在建接待之前，不会产生接待和消息。"""
    bm, want = _oversized(kind)
    ws = _connect(member)
    try:
        sent = ws.send_attachment(kind, bm)
        assert sent["errcode"] == want, f"{kind} 超限应返回 {want}，实际 errcode={sent['errcode']}"
        assert sent["seq"] == 0, f"被拒绝的消息不该有 seq：{sent!r}"
    finally:
        ws.close()


def test_member_bad_cipher_rejected_as_40001(member):
    """会员发损坏的密文（非合法 BContent）：crypto-srv 拒为 bad input，assistant-srv 返回 40001 而非可重试的 50301，且不落库。"""
    from cs_test.member_codec import CS_MSG_TYPE
    from cs_test.member_crypto import text_bmessage

    ws = _connect(member)
    try:
        plain = text_bmessage("[cs-selftest] bad-cipher-reject")
        sent = ws.send_bmessage(CS_MSG_TYPE["CS_TEXT_MSG"], plain, s_content=b"not-a-valid-bcontent")
        assert sent["errcode"] == 40001, f"损坏密文应返回 40001，实际 errcode={sent['errcode']}"
        assert sent["seq"] == 0, f"被拒绝的消息不该有 seq：{sent!r}"
    finally:
        ws.close()


def test_attachment_tea_key_tail_zero_round_trip(member, agent):
    """回归：语音附件的 teaKey 末字节为 0x00（且是 BMessage 最后一个字段），
    零填充上行后 crypto-srv 按 protobuf 字段边界去填充，坐席端应完整拿到 16 字节 teaKey，末字节仍为 0x00。
    """
    uid = member["uid"]
    tail_zero_key = b"\x11" * 15 + b"\x00"
    ws = _connect(member)
    sid = None
    try:
        up, _ = sample_attachment("voice")
        up["teaKey"] = tail_zero_key
        up.pop("fileEncryptType", None)  # 模拟 fileEncryptType=0 不写出，使 teaKey 落在最后一个字段
        sent = ws.send_attachment("voice", up)
        assert sent["errcode"] == NON_ERR, f"voice(tail-zero teaKey) CS_CHAT_ACK errcode={sent['errcode']}"
        assert sent["seq"] > 0
        sid = _find_session(agent, uid)["sessionId"]

        msgs = _ok(agent.timeline(uid, limit=30), "时间线")["msgs"]
        mine = [m for m in msgs if m["clientMsgId"] == sent["client_msg_id"]]
        assert len(mine) == 1
        got = decode("BMessage", base64.b64decode(mine[0]["body"]))
        assert got["teaKey"] == tail_zero_key, f"上行 teaKey 被截断或篡改：{got['teaKey'].hex()}"

        # 客服也回复一条 teaKey 末字节为 0x00 的语音附件，会员能正常收到 0x7004
        down, _ = sample_attachment("voice")
        down["teaKey"] = b"\x22" * 15 + b"\x00"
        down.pop("fileEncryptType", None)
        r = _ok(agent.reply(sid, bi_reply_body_of(down), "cs-selftest-" + uuid.uuid4().hex,
                            msg_type=CS_MSG_TYPE_OF["voice"]), "客服回复 tail-zero voice")
        reply_seq = r["sent"]["seq"]
        d = ws.recv_deliver(match=lambda x: x["seq"] == reply_seq)
        assert d["chat"]["encrypt"] == 1 and d["chat"]["sContent"]
        ws.deliver_ack(d)
        ws.read(reply_seq)

        msgs = _ok(agent.timeline(uid, limit=30), "时间线")["msgs"]
        rep = [x for x in msgs if x["seq"] == reply_seq]
        assert len(rep) == 1
        got_down = decode("BMessage", base64.b64decode(rep[0]["body"]))
        assert got_down["teaKey"] == down["teaKey"], f"下行入库 teaKey 异常：{got_down['teaKey'].hex()}"
    finally:
        if sid:
            _end_quietly(agent, sid)
        ws.close()




# ── 2026-12-09 补：客服已读回执（sync-dm-im c4924d7、d257921）──

def _peer_read_seq(member):
    status, s = member["http"].summary()
    assert status == 200 and s is not None and s["code"] == 0, \
        f"/cs/v1/summary 失败: HTTP {status} code={s['code'] if s else None}"
    return s["peerReadSeq"]


def test_agent_read_receipt_0x7009(member, agent):
    """客服显式上报已读 → 会员收到 0x7009（readSeq 覆盖到会员这条消息），summary 的 peerReadSeq 同步前移；
    再报一次同样的位置不前移，也不再推 0x7009。

    口径：peerReadSeq 是会员维度的，跨接待只增不减（$max），只有客服的 AgentRead 会推进它。d257921 起
    客服打开会话不再自动推进，由 BI 显式上报。dev 没部署 c4924d7 时 summary 没有这个字段（解出 0），
    也收不到 0x7009，用例失败并给出提示。
    跑的时候别在 BI 工作台打开这位会员的会话：bi-web 收到消息会自动补报已读，0x7009 可能提前到。
    """
    from cs_test.member_ws import CS_PEER_READ_DELIVER

    uid = member["uid"]
    ws = _connect(member)
    opened = []
    try:
        before = _peer_read_seq(member)
        sent = _send(ws, f"{TAG} 已读回执 {uuid.uuid4().hex[:8]}")
        assert sent["seq"] > before, f"新消息 seq 应大于原来的 peerReadSeq：{sent['seq']} <= {before}"
        sess = _find_session(agent, uid)
        sid = sess["sessionId"]
        opened.append(sid)

        # 1. 客服上报已读到这条消息，会员收到 0x7009
        rd = _ok(agent.read_session(sid, sent["seq"]), "客服已读")
        assert rd["readSeq"] >= sent["seq"]
        try:
            body = ws.recv_cs(CS_PEER_READ_DELIVER, match=lambda x: x["readSeq"] >= sent["seq"])
        except TimeoutError:
            pytest.fail(f"客服已读后 {_timeout()}s 内没收到 0x7009：dev 是否已部署含 sync-dm-im c4924d7 的 "
                        f"assistant-srv 和 im-gateway（im-gateway 的下行白名单要有 0x7009）")
        peer = decode("CsPeerReadDeliver", body)
        assert peer["readSeq"] >= sent["seq"]

        # 2. summary 的 peerReadSeq 同步前移
        after = _peer_read_seq(member)
        assert after >= peer["readSeq"], \
            f"summary 的 peerReadSeq 应前移到 ≥ {peer['readSeq']}：{before} → {after}（未部署 c4924d7 时为 0）"

        # 3. 再报同一位置：不前移，不再推
        _ok(agent.read_session(sid, sent["seq"]), "客服重复已读")
        assert ws.expect_no_cs(CS_PEER_READ_DELIVER, timeout=3), "已读位置没变时不该再推 0x7009"
        assert _peer_read_seq(member) == after, "重复上报同一位置后 peerReadSeq 不该变"
    finally:
        for s in opened:
            _end_quietly(agent, s)
        ws.close()


# ---------------------------------------------------------------- 有进行中时点离线（2026-12-09）

CS_BUSY_OFFLINE = 40901  # im-common/proto/assistantsrv/errcode.go: CodeAgentBusyOffline


def test_offline_rejected_while_serving(member, agent):
    """需求 v1.9 验收 10：名下还有进行中会话时点离线，被拒绝（40901），状态保持在线，会话不转移。

    服务端还是旧版本时，点离线会进入申请离线（status=2）；这里在收尾时点回在线，
    不让测试客服停在申请离线、结束会话后自动离线，影响后面的用例。
    """
    ws = _connect(member)
    sid = None
    try:
        _send(ws, f"{TAG} 离线被拒 {uuid.uuid4().hex[:8]}")
        sid = _find_session(agent, member["uid"])["sessionId"]

        r = agent.set_status(0)
        me = _ok(agent.me(), "客服 me")
        assert r.code == CS_BUSY_OFFLINE, (
            f"有进行中时点离线应返回 {CS_BUSY_OFFLINE}，实际 code={r.code} msg={r.msg!r} "
            f"status={me.get('status')}（得到 0 且 status=2 说明 assistant-srv 还没部署 2026-12-09 的改动）")
        assert r.msg == "还有进行中会话，结束后才能离线", f"提示文案不对：{r.msg!r}"
        assert me.get("status") == AGENT_ONLINE, f"被拒后应保持在线：{me!r}"
        detail = _ok(agent.session_detail(sid), "会话详情")["session"]
        assert detail.get("endedAt", 0) == 0, f"会话不应被结束：{detail!r}"
        assert any(s["sessionId"] == sid for s in _ok(agent.serving(), "进行中列表")["sessions"]), \
            "会话应仍在本客服的进行中"
    finally:
        if _ok(agent.me(), "客服 me").get("status") != AGENT_ONLINE:
            agent.set_status(AGENT_ONLINE)  # 旧版本会进申请离线，点回在线
        if sid:
            _end_quietly(agent, sid)
        ws.close()


# ---------------------------------------------------------------- 客服已读超出会话范围（2026-12-17）

READ_OVERSHOOT = 10  # 故意多报的条数，要大于会员两次发消息之间服务端插入的消息数（欢迎语等）


def _serving_session_ids(agent, uid):
    """收尾用，不走 _ok：pytest.fail 不是 Exception，在 finally 里抛出会盖掉用例本来的结果。"""
    r = agent.serving()
    if r.code != CS_OK or not r.data:
        return []
    return [s["sessionId"] for s in r.data.get("sessions", []) if s["userId"] == uid]


def test_agent_read_clamped_to_session(member, agent):
    """客服上报的已读位置超出会话范围时，服务端按会话的最后一条算（sync-dm-im 2435f47，12-16 代码审计 P2-5）。

    1. 进行中：报「会员这条 seq + 10」，返回的 readSeq 小于会员下一条消息的 seq，
       summary 的 peerReadSeq 也小于它（会员新发的消息不会一发出就显示已读）。
    2. 已结束：客服结束后会员再发一条进新接待，对旧接待报「新消息 seq + 10」，
       readSeq 和 peerReadSeq 都停在新接待开始之前。

    assistant-srv 没部署 2435f47 时第 1 步失败并停下，这位会员的 peerReadSeq 会被推高最多 10 条，
    会员再发十来条就恢复（在那之前本用例和 test_agent_read_receipt_0x7009 的前置检查过不了）。
    跑的时候别在 BI 工作台打开这位会员的会话：bi-web 收到消息会自动补报已读。
    """
    uid = member["uid"]
    ws = _connect(member)
    opened = []
    try:
        before = _peer_read_seq(member)
        sent = _send(ws, f"{TAG} 已读越界 {uuid.uuid4().hex[:8]}")
        if sent["seq"] <= before:
            pytest.skip(f"这位会员的 peerReadSeq（{before}）不小于新消息 seq（{sent['seq']}），"
                        "多半是之前在没部署 2435f47 的环境跑过本用例；会员再发几条后重跑")
        sid = _find_session(agent, uid)["sessionId"]
        opened.append(sid)

        # 1. 进行中的接待：报超了按当时最新一条算
        asked = sent["seq"] + READ_OVERSHOOT
        rd = _ok(agent.read_session(sid, asked), "客服已读（超出范围）")
        nxt = _send(ws, f"{TAG} 已读越界后再发 {uuid.uuid4().hex[:8]}")
        assert sent["seq"] <= rd["readSeq"] < nxt["seq"], (
            f"客服已读应夹到会话最新一条：报 {asked}，返回 {rd['readSeq']}，会员下一条 seq {nxt['seq']}"
            f"（不小于下一条说明 assistant-srv 没部署 sync-dm-im 2435f47）")
        peer = _peer_read_seq(member)
        assert peer < nxt["seq"], f"会员新发的消息不该显示已读：peerReadSeq {peer}，新消息 seq {nxt['seq']}"

        # 2. 已结束的接待：不超过下一次接待开始之前
        _ok(agent.end(sid), "客服结束")
        opened.remove(sid)
        again = _send(ws, f"{TAG} 结束后再发 {uuid.uuid4().hex[:8]}")
        asked = again["seq"] + READ_OVERSHOOT
        rd2 = _ok(agent.read_session(sid, asked), "客服已读（已结束的接待）")
        assert rd["readSeq"] <= rd2["readSeq"] < again["seq"], (
            f"已结束接待的已读不该越过新接待的第一条：报 {asked}，返回 {rd2['readSeq']}，新接待第一条 seq {again['seq']}")
        peer2 = _peer_read_seq(member)
        assert peer2 < again["seq"], f"新接待的消息不该显示已读：peerReadSeq {peer2}，新消息 seq {again['seq']}"
    finally:
        for s in opened:
            _end_quietly(agent, s)
        try:  # 第 2 步开的新接待分给谁不确定，在本客服名下的一并结束
            for s in _serving_session_ids(agent, uid):
                _end_quietly(agent, s)
        except Exception:
            pass
        ws.close()
