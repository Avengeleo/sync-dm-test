"""私人助理自测公共配置：环境变量、fixtures。

两种访问方式，gateway 直连优先：

gateway 直连（本地自测，推荐）：
- CS_GATEWAY_BASE_URL      assistant-gateway 地址，例如 http://127.0.0.1:3810
- CS_INTERNAL_TOKEN        和 assistant-gateway 的 admin.internalToken 相同
- CS_ADMIN_ID              BI 账号 ID（客服），例如 1001
- CS_SUPER_ADMIN_ID        超级管理员 ID（读配置用），缺省同 CS_ADMIN_ID 并带超级管理员头

bi-api 反代（测试环境）：
- CS_BI_BASE_URL           bi-admin 地址，缺省取 BI_BASE_URL
- BI_TOKEN                 客服账号的 BI 登录 token（X-Chat-admin），缺省取 BI_TOKEN

通用：
- CS_MEMBER_HTTP_BASE_URL  http-gateway 地址，用来测 /cs/v1 未登录被拒绝（没配时用 IM_HTTP_BASE_URL）
- CS_ALLOW_WRITE=1         允许写测试环境数据（只做幂等的状态回写），默认只读
- CS_RUN_UNIT=1            运行单元自测（go test / node --test），默认不跑
- CS_IM_REPO / CS_BI_WEB_REPO / CS_BI_API_REPO   本地仓库路径
- CS_NODE_BIN              node 可执行文件
- CS_TEST_MONGO_URI / CS_TEST_REDIS_ADDR         assistant-srv biz/store 单元测试需要

没配的黑盒用例会 skip，不会失败。
"""

import pytest

from cs_test.client import BI_PREFIX, GATEWAY_PREFIX, CsBiClient
from cs_test.settings import env, member_http

WRONG_TOKEN = "cs-selftest-wrong-internal-token"


def _mode():
    if env("CS_GATEWAY_BASE_URL"):
        return "gateway"
    if env("CS_BI_BASE_URL") or env("BI_BASE_URL"):
        return "bi"
    return None


@pytest.fixture(scope="session")
def cs_mode():
    mode = _mode()
    if mode is None:
        pytest.skip("未配置 CS_GATEWAY_BASE_URL（本地）或 CS_BI_BASE_URL / BI_BASE_URL（测试环境）")
    return mode


@pytest.fixture(scope="session")
def bi_client(cs_mode):
    """已登录的客服客户端。"""
    timeout = float(env("BI_HTTP_TIMEOUT") or 15)
    if cs_mode == "gateway":
        internal = env("CS_INTERNAL_TOKEN")
        admin = env("CS_ADMIN_ID")
        if not internal or not admin:
            pytest.skip("gateway 模式需要 CS_INTERNAL_TOKEN 和 CS_ADMIN_ID")
        return CsBiClient(
            env("CS_GATEWAY_BASE_URL"),
            prefix=GATEWAY_PREFIX,
            headers={"X-Cs-Internal-Token": internal, "X-Cs-Admin-Id": admin},
            timeout=timeout,
        )
    token = env("BI_TOKEN")
    if not token:
        pytest.skip("bi 模式需要 BI_TOKEN（客服账号的 BI 登录 token）")
    return CsBiClient(
        env("CS_BI_BASE_URL") or env("BI_BASE_URL"),
        prefix=BI_PREFIX,
        headers={"X-Chat-admin": token},
        timeout=timeout,
    )


@pytest.fixture(scope="session")
def super_client(cs_mode, bi_client):
    """超级管理员客户端（读配置用）。bi 模式下由 bi-api 按 BI 账号决定，直接复用 bi_client。"""
    if cs_mode == "bi":
        return bi_client
    internal = env("CS_INTERNAL_TOKEN")
    admin = env("CS_SUPER_ADMIN_ID") or env("CS_ADMIN_ID")
    return CsBiClient(
        env("CS_GATEWAY_BASE_URL"),
        prefix=GATEWAY_PREFIX,
        headers={"X-Cs-Internal-Token": internal, "X-Cs-Admin-Id": admin, "X-Cs-Super-Admin": "1"},
    )


@pytest.fixture(scope="session")
def anon_client(cs_mode):
    """不带任何鉴权头的客户端，用来测未登录被拒绝。"""
    if cs_mode == "gateway":
        return CsBiClient(env("CS_GATEWAY_BASE_URL"), prefix=GATEWAY_PREFIX)
    return CsBiClient(env("CS_BI_BASE_URL") or env("BI_BASE_URL"), prefix=BI_PREFIX)


@pytest.fixture(scope="session")
def wrong_secret_client(cs_mode):
    """gateway 模式：内部密钥错误的客户端。bi 模式下没有对应入口，返回 None。"""
    if cs_mode != "gateway":
        return None
    admin = env("CS_ADMIN_ID") or "1001"
    return CsBiClient(
        env("CS_GATEWAY_BASE_URL"),
        prefix=GATEWAY_PREFIX,
        headers={"X-Cs-Internal-Token": WRONG_TOKEN, "X-Cs-Admin-Id": admin},
    )


@pytest.fixture(scope="session")
def member_base_url():
    url = member_http()[0]
    if not url:
        pytest.skip("未配置 CS_MEMBER_HTTP_BASE_URL 或 IM_HTTP_BASE_URL（http-gateway 地址）")
    return url.rstrip("/")


@pytest.fixture(scope="session")
def allow_write():
    if env("CS_ALLOW_WRITE") != "1":
        pytest.skip("写操作默认关闭，设置 CS_ALLOW_WRITE=1 后再跑")


# ── 2026-12-09 补：非客服账号（test_12 用户详情条数、test_13 附件凭证共用）──

@pytest.fixture(scope="session")
def non_agent_client(cs_mode, bi_client):
    """已登录 BI 但没绑定客服的账号，先确认它的 me 返回 40301。

    gateway 模式：用没绑定的 BI 账号 ID（CS_NON_AGENT_ADMIN_ID，缺省 999999999）直接构造。
    bi 模式：需要一个非客服账号的 BI 登录 token（CS_NON_AGENT_BI_TOKEN），没配就跳过。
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
    if me.code != 40301:
        pytest.skip(f"这个账号不是「非客服」（me 返回 code={me.code}），换一个没绑定的账号再跑")
    return client


# ── 2026-12-18 补：test_15 排到最后 ──


def pytest_collection_modifyitems(config, items):
    """把 test_15（两个会员同时进线）挪到最后跑。

    它按负载把会员 A、B 的新接待分给两位在线客服，bi 模式只能结束分给本账号的那条；分给别人的会挂到超时。
    排在它后面、要求会员 A 的接待在本客服名下的用例（test_18～test_22）会因此整批跳过（2026-12-18 dev 全量 7 条）。
    """
    tail = [i for i in items if "test_15_two_members_assign" in str(i.fspath)]
    if tail:
        ids = {id(i) for i in tail}
        items[:] = [i for i in items if id(i) not in ids] + tail
