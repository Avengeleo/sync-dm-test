"""B-11：BI 用户详情的「客服会话」条数（只读，默认执行）。

接口：GET /cs/admin/v1/users/{userId}/session_count → data {"count": N}
（bi 模式经 bi-api 反代 /admin/cs/admin/v1/...，bi-api 不用改）。
对应 sync-dm-im 3e704cd：assistant-srv 的 UserSessionCount 和 assistant-gateway 的 RegisterUserStats。

口径（BI 开发指南 §4.4）：
- 统计该用户的全部接待，不分状态（进行中、待接入、已结束都算）。
- 只要求 BI 登录，不要求是客服：看用户详情的多半是运营、风控，非客服不返回 40301。
- userId 不是正整数返回 40001；用户不存在或没接待过返回 0。

条数和会话记录按同一 userId、不加其它条件时的 total 走同一个 Mongo 条件（{"userId": ...}），
所以这里用会话记录的 total 交叉核对。

对应验收：18（用户详情的客服会话条数）。dev 部署含 3e704cd 的 develop 之前这里会 404 失败。
"""

import pytest

from cs_test.client import CS_OK, GATEWAY_PREFIX, CsBiClient
from cs_test.settings import env, member_http

pytestmark = [pytest.mark.cs]

CODE_PARAM_INVALID = 40001
CODE_NOT_AGENT = 40301
# 不存在的用户：服务端不校验用户是否存在，按 0 返回
NO_SESSION_USER_ID = 999999999
NOT_DEPLOYED = "HTTP 404：该环境没有 session_count 路由（assistant-gateway 未部署 B-11，即 sync-dm-im 3e704cd）"


def _count(client, user_id, auth=True):
    return client.get(f"{client.prefix}/users/{user_id}/session_count", auth=auth)


def _ok_count(env_, what):
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code == CS_OK, f"{what} 失败: {env_!r}"
    data = env_.data
    assert isinstance(data, dict) and isinstance(data.get("count"), int), f"{what}：data 应为 {{'count': int}}，实际 {data!r}"
    assert data["count"] >= 0, f"{what}：count 不该为负: {data!r}"
    return data["count"]


def _records_total(bi_client, user_id):
    env_ = bi_client.records(userId=user_id, page=1, size=1)
    assert env_.code == CS_OK, f"会话记录查询失败: {env_!r}"
    return env_.data["total"]


@pytest.fixture(scope="module")
def user_with_sessions(bi_client):
    """有接待的会员：优先用会员测试账号（IM_USER_ID / CS_MEMBER_USER_ID），没配就取会话记录第一行的用户。"""
    uid = member_http()[2]
    if uid:
        return int(uid)
    env_ = bi_client.records(page=1, size=1)
    assert env_.code == CS_OK, f"会话记录查询失败: {env_!r}"
    rows = env_.data.get("sessions") or []
    if not rows:
        pytest.skip("会话记录为空，也没配会员测试账号，找不到有接待的用户")
    return int(rows[0]["userId"])


def test_count_matches_records_total(bi_client, user_with_sessions):
    """有接待的用户：条数 ≥ 1，且等于会话记录按该 userId 筛出的 total。"""
    count = _ok_count(_count(bi_client, user_with_sessions), f"用户 {user_with_sessions} 的会话条数")
    total = _records_total(bi_client, user_with_sessions)
    if total == 0:
        pytest.skip(f"用户 {user_with_sessions} 在会话记录里没有接待，换一个有接待的会员再跑")
    assert count == total, f"用户 {user_with_sessions}：条数 {count} 应等于会话记录 total {total}（同一 userId 条件）"


def test_count_zero_for_user_without_sessions(bi_client):
    count = _ok_count(_count(bi_client, NO_SESSION_USER_ID), f"用户 {NO_SESSION_USER_ID} 的会话条数")
    assert count == 0, f"没接待过的用户应返回 0，实际 {count}"


@pytest.mark.parametrize("bad", ["0", "-1", "abc"])
def test_bad_user_id_rejected(bi_client, bad):
    env_ = _count(bi_client, bad)
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code == CODE_PARAM_INVALID, f"userId={bad!r} 应返回 {CODE_PARAM_INVALID}，实际 {env_!r}"


def test_without_auth_rejected(anon_client):
    env_ = _count(anon_client, NO_SESSION_USER_ID, auth=False)
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code != CS_OK, f"未登录应被拒绝，实际拿到成功响应: {env_!r}"


def test_non_agent_can_query(cs_mode, bi_client):
    """非客服账号也能查（看用户详情的不一定是客服）。

    gateway 模式：换一个没绑定的 BI 账号 ID（CS_NON_AGENT_ADMIN_ID，缺省 999999999），先确认它的 me 是 40301，
    再查条数应成功。bi 模式需要一个非客服账号的 BI_TOKEN（CS_NON_AGENT_BI_TOKEN），没配就跳过。
    """
    if cs_mode == "gateway":
        internal = env("CS_INTERNAL_TOKEN")
        if not internal:
            pytest.skip("gateway 模式需要 CS_INTERNAL_TOKEN")
        client = CsBiClient(
            env("CS_GATEWAY_BASE_URL"),
            prefix=GATEWAY_PREFIX,
            headers={"X-Cs-Internal-Token": internal, "X-Cs-Admin-Id": env("CS_NON_AGENT_ADMIN_ID") or "999999999"},
        )
    else:
        token = env("CS_NON_AGENT_BI_TOKEN")
        if not token:
            pytest.skip("bi 模式需要非客服账号的 BI 登录 token（CS_NON_AGENT_BI_TOKEN）")
        client = CsBiClient(bi_client.base_url, prefix=bi_client.prefix, headers={"X-Chat-admin": token})
    me = client.me()
    if me.code != CODE_NOT_AGENT:
        pytest.skip(f"这个账号是客服（me 返回 {me.code}），换一个没绑定的账号再跑")
    _ok_count(_count(client, NO_SESSION_USER_ID), "非客服账号查会话条数")
