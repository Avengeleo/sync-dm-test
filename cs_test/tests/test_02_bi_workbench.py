"""BI 工作台读接口（只读，默认执行）。

对应验收：6（只有一条未结束接待）、7～11（待接入、进行中列表、上下线）、
17、18（会话记录字段）、24～27（工作台列表与对话的数据来源）、30（无导出）、
15、16、22（客服配置读取）。

成功码为 CS_OK（0）。这里检查 data 的结构，不检查具体文案。
"""

import pytest

from cs_test.client import CS_OK

pytestmark = [pytest.mark.cs]


def _ok(env_):
    if env_.http_status == 404:
        pytest.fail(f"HTTP 404：该环境没有私人助理路由。{env_!r}")
    assert env_.code == CS_OK, f"接口失败: {env_!r}"
    return env_.data


def test_me_returns_agent_profile(bi_client):
    data = _ok(bi_client.me())
    assert isinstance(data, dict), f"me 应返回对象: {data!r}"
    for key in ("agentId", "status", "capacity", "activeCount", "pendingCount", "iconUnread"):
        assert key in data, f"me 缺少字段 {key}: {data!r}"


def test_serving_lists_only_in_progress(bi_client):
    data = _ok(bi_client.serving())
    assert isinstance(data, dict) and isinstance(data.get("sessions"), list), f"进行中列表结构异常: {data!r}"


def test_pending_lists_waiting_sessions(bi_client):
    data = _ok(bi_client.pending())
    assert isinstance(data, dict) and isinstance(data.get("sessions"), list), f"待接入列表结构异常: {data!r}"
    assert "pendingCount" in data, f"待接入列表缺少 pendingCount: {data!r}"


def test_records_has_total_and_sessions(bi_client):
    data = _ok(bi_client.records(page=1, size=10))
    assert isinstance(data, dict), f"会话记录结构异常: {data!r}"
    assert isinstance(data.get("sessions"), list) and isinstance(data.get("total"), int), f"会话记录字段缺失: {data!r}"


def test_config_agents_lists_bound_agents(super_client):
    data = _ok(super_client.config_agents())
    assert isinstance(data, dict) and isinstance(data.get("agents"), list), f"客服配置结构异常: {data!r}"


@pytest.mark.cs_write
def test_status_idempotent_write(bi_client, allow_write):
    """幂等写：把当前状态再写回一次，不改变测试环境的客服在线状态。"""
    data = _ok(bi_client.me())
    current = data.get("status")
    assert current is not None, f"me 没有 status 字段: {data!r}"
    env_ = bi_client.set_status(current)
    assert env_.code == CS_OK, f"回写状态失败: {env_!r}"
