"""客服「挂起」（测试环境黑盒，会写数据）。需求 v1.17 第三节、「BI · 客服状态」、验收 37、38，2026-12-23。

规则：
- 随时可切，没有条件；不再分配新会话，已接入的照常回复、结束；全部结束后仍是挂起，不自动离线。
- 名下还有进行中会话时，挂起和在线一样不能离线（40901）。
- 改回在线后，待接入按原规则补进来。

需要：客服在线且没满；CS_ALLOW_WRITE=1；assistant-srv 已部署挂起（没部署时切挂起返回 40001，用例失败并说明原因）。
跑的时候客服会短暂挂起，收尾一律切回在线。
"""

import time
import uuid

import pytest

from cs_test.flow_helpers import (  # noqa: F401  member、agent 是 fixture
    H5,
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
    serving_ids,
)
from cs_test.multi_member import AGENT_ONLINE

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

AGENT_OFFLINE, AGENT_SUSPENDED = 0, 3
CS_BUSY_OFFLINE = 40901  # im-common/proto/assistantsrv/errcode.go: CodeAgentBusyOffline
ASSIGN_WAIT = 5.0        # 分配是异步的，等这么久还没进来才算没分


def _suspend(agent):
    r = agent.set_status(AGENT_SUSPENDED)
    assert r.code == 0, f"切挂起失败 code={r.code} msg={r.msg!r}（40001 说明 assistant-srv 还没部署 2026-12-23 的挂起）"
    assert r.data["status"] == AGENT_SUSPENDED, f"切挂起后返回的状态不对：{r.data!r}"


def _status(agent):
    return ok(agent.me(), "客服 me").get("status")


def _back_online(agent):
    """收尾用，出错不抛。"""
    try:
        agent.set_status(AGENT_ONLINE)
    except Exception:
        pass


def _pending_ids(agent, uid):
    return [s["sessionId"] for s in ok(agent.pending(), "待接入列表")["sessions"] if s["userId"] == uid]


def _wait_until(pred, wait):
    deadline = time.time() + wait
    while True:
        if pred():
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.5)


def test_suspend_keeps_serving(member, agent):
    """验收 37 前半：有进行中会话时挂起立即生效；离线仍被拒绝；还能回复、能结束；全部结束后仍是挂起。"""
    uid = member["uid"]
    ws = connect_as(member, H5)
    try:
        send(ws, f"{TAG} 挂起-开场 {uuid.uuid4().hex[:8]}")
        sid = find_session(agent, uid)["sessionId"]
        _suspend(agent)
        _suspend(agent)  # 重复切，不变

        r = agent.set_status(AGENT_OFFLINE)
        assert r.code == CS_BUSY_OFFLINE, f"挂起且有进行中时点离线应返回 {CS_BUSY_OFFLINE}：code={r.code} msg={r.msg!r}"
        assert _status(agent) == AGENT_SUSPENDED, "离线被拒后应仍是挂起"
        assert sid in serving_ids(agent, uid), "挂起不该把已接入的会话转走"

        seq, _ = reply_text(agent, sid, f"{TAG} 挂起中回复 {uuid.uuid4().hex[:8]}")
        assert seq > 0
        ok(agent.end(sid), "挂起中结束会话")
        assert sid not in serving_ids(agent, uid)
        assert _status(agent) == AGENT_SUSPENDED, "会话结束后应仍是挂起，不自动离线"
    finally:
        _back_online(agent)
        end_serving_of(agent, uid)
        close_quietly(ws)


def test_suspended_agent_gets_no_new_session(member, agent):
    """验收 37 后半和 38：挂起后会员进线不分给他；改回在线后，还在待接入的那条补进来。

    环境里另有在线没满的客服时，新会话会分给那位，本账号结束不了，挂到超时；这时只断言「没分给挂起的客服」，
    补分配那一段跳过。
    """
    uid = member["uid"]
    end_serving_of(agent, uid)  # 确保下面这条消息开的是新接待
    ws = connect_as(member, H5)
    try:
        _suspend(agent)
        send(ws, f"{TAG} 挂起后进线 {uuid.uuid4().hex[:8]}")
        assert not _wait_until(lambda: serving_ids(agent, uid), ASSIGN_WAIT), "新会话分给了挂起的客服"

        waiting = _pending_ids(agent, uid)
        if not waiting:
            pytest.skip("新会话分给了另一位在线客服，没有待接入可补；「没分给挂起的客服」已核对")
        assert ok(agent.set_status(AGENT_ONLINE), "改回在线")["status"] == AGENT_ONLINE
        assert _wait_until(lambda: waiting[0] in serving_ids(agent, uid), ASSIGN_WAIT), \
            f"改回在线后 {ASSIGN_WAIT} 秒内，待接入 {waiting[0]} 没有补进来"
    finally:
        _back_online(agent)
        end_serving_of(agent, uid)
        close_quietly(ws)


def test_suspend_when_idle_can_go_offline(agent, allow_write):
    """没有进行中会话时，挂起可以直接离线，离线也可以直接挂起。"""
    active = ok(agent.me(), "客服 me").get("activeCount", 0)
    if active > 0:
        pytest.skip(f"客服还有 {active} 条进行中，这条用例要求开始时没有进行中")
    try:
        _suspend(agent)
        assert ok(agent.set_status(AGENT_OFFLINE), "挂起切离线")["status"] == AGENT_OFFLINE
        _suspend(agent)
        assert _status(agent) == AGENT_SUSPENDED
    finally:
        _back_online(agent)
