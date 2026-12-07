"""会员侧 /cs/v1 实际调用（protobuf，需要真实会员 token）。

需要（CS_MEMBER_* 没配时复用 im_test 的 IM_HTTP_BASE_URL、IM_TOKEN、IM_USER_ID）：
- CS_MEMBER_HTTP_BASE_URL   http-gateway 地址
- CS_MEMBER_TOKEN           会员 token（Authorization 的 token 部分）
- CS_MEMBER_USER_ID         会员 userId（Authorization 的 userId 部分）

都没配则 skip。写操作（mute）需要 CS_ALLOW_WRITE=1，并且只做幂等回写。

对应验收：3（只打开不建会话：summary 不建接待）、6（历史按 seq 连续、未读）、
21（附件地址鉴权的入口在 /cs/v1/file/url，这里不覆盖）。
"""

import pytest

from cs_test.client import CsMemberClient
from cs_test.settings import member_http

pytestmark = [pytest.mark.cs]


@pytest.fixture(scope="session")
def member_client():
    url, token, uid = member_http()
    if not (url and token and uid):
        pytest.skip("需要 CS_MEMBER_HTTP_BASE_URL、CS_MEMBER_TOKEN、CS_MEMBER_USER_ID（或 IM_HTTP_BASE_URL、IM_TOKEN、IM_USER_ID）")
    return CsMemberClient(url, token, uid)


def _ok(status, body):
    assert status == 200, f"HTTP {status}"
    assert body is not None, "响应为空"
    assert body["code"] == 0, f"业务失败 code={body['code']} msg={body['msg']!r}"
    return body


def test_summary_returns_unread_and_profile(member_client):
    body = _ok(*member_client.summary())
    assert isinstance(body["unread"], int) and body["unread"] >= 0
    assert isinstance(body["mute"], bool)


def test_summary_does_not_create_session(member_client):
    """只打开不建会话：summary 只读，两次调用之间 readSeq 和 unread 不应因为它变化。"""
    first = _ok(*member_client.summary())
    second = _ok(*member_client.summary())
    assert first["readSeq"] == second["readSeq"]
    assert first["unread"] == second["unread"]


def test_msg_by_seq_returns_ordered_page(member_client):
    body = _ok(*member_client.msg_by_seq(base_seq=0, count=30, direction=1))
    seqs = [m["seq"] for m in body["msgs"]]
    # 契约（R1 响应字段）：msgs 为 seq 升序，只含用户可见消息
    assert seqs == sorted(seqs), f"msgs 应按 seq 升序返回: {seqs}"
    assert len(body["msgs"]) <= 30
    assert body["maxSeq"] >= body["minSeq"]


def test_msg_by_seq_only_user_visible(member_client):
    """/msg/by_seq 只返回用户可见消息（不含后台提示）。CsMsg 没有 visibility 字段，这里只看 sysCode/senderType 组合。"""
    body = _ok(*member_client.msg_by_seq(base_seq=0, count=30))
    for m in body["msgs"]:
        assert m["senderType"] in (1, 2, 3), f"未知 senderType: {m!r}"
        assert m["cipher"] is not None or m["sysText"], f"消息既无密文也无系统文案: {m!r}"


def test_key_returns_assistant_public_key(member_client):
    body = _ok(*member_client.key())
    assert body["assistantUid"] == 10000, f"私人助理 uid 应为 10000（assistant.key_uid）: {body['assistantUid']}"
    assert body["assistantPublicKey"].startswith("-----BEGIN"), "公钥应为 PEM"


def test_unauthenticated_key_rejected(member_client):
    status, _ = member_client.key()  # 先确认已登录能通
    assert status == 200
    status, body = member_client.call("/cs/v1/key", "CsKeyReq", {"userId": 0}, "CsKeyResp", auth=False)
    assert status == 401, f"未登录应 401，实际 {status}"


@pytest.mark.cs_write
def test_mute_idempotent_write(member_client, allow_write):
    """幂等写：把当前免打扰状态再写一次。"""
    current = _ok(*member_client.summary())["mute"]
    body = _ok(*member_client.mute(current))
    assert body["mute"] == current
