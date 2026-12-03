"""BI 侧鉴权：未登录、错误内部密钥都必须被拒绝。

先断言路由存在（HTTP 非 404），再断言没有返回成功（code != CS_OK）。
否则路由没部署时 404 也会被当成“鉴权通过”。

对应验收：15、16（角色判断的入口）、19（附件鉴权入口在 B-12）。
"""

import pytest

from cs_test.client import CS_OK

pytestmark = [pytest.mark.cs]

NOT_DEPLOYED = "HTTP 404：该环境没有私人助理路由（cs_proxy 未部署，或网关没转发）"


def _assert_rejected(env_):
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code != CS_OK, f"应被拒绝，实际拿到成功响应: {env_!r}"


def test_me_without_auth_rejected(anon_client):
    _assert_rejected(anon_client.me(auth=False))


def test_serving_without_auth_rejected(anon_client):
    _assert_rejected(anon_client.serving(auth=False))


def test_pending_without_auth_rejected(anon_client):
    _assert_rejected(anon_client.pending(auth=False))


def test_wrong_internal_secret_rejected(wrong_secret_client):
    """gateway 模式：错误的内部密钥必须被拒绝（RequireBI 的常量时间比较）。"""
    if wrong_secret_client is None:
        pytest.skip("bi 模式下没有直连 gateway，改测 test_internal_me_with_wrong_secret_rejected")
    _assert_rejected(wrong_secret_client.me())


def test_internal_me_with_wrong_secret_rejected(cs_mode, anon_client):
    """bi 模式：bi-api 的内部接口只让持有内部密钥的 assistant-gateway 访问。"""
    if cs_mode != "bi":
        pytest.skip("gateway 直连模式没有 bi-api 内部接口")
    _assert_rejected(anon_client.internal_me("cs-selftest-wrong-secret"))
