"""两个会员同时进线，按负载分给客服（验收 7～9 的黑盒补充；测试环境，会写数据）。2026-12-09 补。

对应 CASES.md 4.4「两个会员同时分配给不同客服，还没有黑盒」。分配规则见 cs_test/multi_member.py：
每分一条都重新比较，进行中条数少的优先，相同时绑定早的优先。所以两位在线客服负载相同时，
两个新会话一定分给不同的人；负载不同时可能都给负载低的那位。用例按开始时的客服列表算出预期，
比较两条会话实际分给了谁（不管哪个会员先到，分走的客服集合是一样的）。

需要：
- CS_ALLOW_WRITE=1
- 会员 A：同 test_07；会员 B：CS_MEMBER2_USER_ID / CS_MEMBER2_TOKEN（或 im_test 的 IM_USER_ID2 / IM_TOKEN2）
- 客服配置：同 test_02；读客服列表要超级管理员（gateway 模式自动带超级管理员头）
- 测试环境至少两位客服在线且没满，待接入为空；不满足时 skip
- 两个会员已有未结束接待时，先结束它：gateway 模式可代任何客服结束；bi 模式只能结束分给本账号的，
  分给别人的会 skip

可选：CS_METRICS_URL（assistant-srv 的 /metrics，多个实例逗号分隔），配了就核对 assistant_assign_wait_seconds 至少多了两个样本。

dev 上有人同时在进线或结束会话时，负载会在用例中途变化，预期可能不准，失败信息里会带上开始时的客服负载。
"""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from cs_test.client import GATEWAY_PREFIX, CsBiClient
from cs_test.flow_helpers import TAG, connect, member, ok, send  # noqa: F401  member 是 fixture
from cs_test.metrics_scrape import metrics_urls, scrape, wait_delta
from cs_test.multi_member import (SESSION_PENDING, SESSION_SERVING, drain_candidates, open_sessions,
                                  second_member, simulate_assign, wait_session)
from cs_test.settings import env


@pytest.fixture(scope="module")
def member_b(allow_write):
    m = second_member()
    if m is None:
        pytest.skip("需要第二个会员：CS_MEMBER2_USER_ID / CS_MEMBER2_TOKEN（或 IM_USER_ID2 / IM_TOKEN2）")
    return m


def _agents(super_client):
    env_ = super_client.config_agents()
    if env_.code != 0:
        pytest.skip(f"读客服列表失败（code={env_.code}），bi 模式要用超级管理员的 BI_TOKEN")
    return env_.data["agents"]


def _agent_client(cs_mode, bi_client, agents, agent_id):
    """能以这位客服身份操作的客户端：gateway 模式直接代入它的 adminId；bi 模式只有本账号。"""
    if cs_mode == "gateway":
        admin = next((a.get("adminId") for a in agents if a["agentId"] == agent_id), None)
        if admin:
            return CsBiClient(env("CS_GATEWAY_BASE_URL"), prefix=GATEWAY_PREFIX,
                              headers={"X-Cs-Internal-Token": env("CS_INTERNAL_TOKEN"), "X-Cs-Admin-Id": str(admin)})
        return None
    me = bi_client.me()
    if me.code == 0 and (me.data or {}).get("agentId") == agent_id:
        return bi_client
    return None


def _end(cs_mode, bi_client, agents, sess):
    c = _agent_client(cs_mode, bi_client, agents, sess.get("agentId"))
    if c is None:
        return False
    return c.end(sess["sessionId"]).code == 0


def _clear_open(cs_mode, bi_client, super_client, uid):
    """结束会员未结束的接待，保证下一条消息会新建接待。结束不了的 skip。"""
    for s in open_sessions(bi_client, uid):
        if s["status"] == SESSION_PENDING:
            pytest.skip(f"会员 {uid} 有一条待接入的接待，没法代为结束，等它超时后再跑")
        if not _end(cs_mode, bi_client, _agents(super_client), s):
            pytest.skip(f"会员 {uid} 有一条进行中的接待分给了客服 {s.get('agentId')}，bi 模式下没法代为结束")


def _send_once(m, text):
    ws = connect(m)
    try:
        return send(ws, text)
    finally:
        ws.close()


def test_two_members_assigned_by_load(cs_mode, bi_client, super_client, member, member_b):
    uids = [member["uid"], member_b["uid"]]
    assert uids[0] != uids[1], "会员 A 和会员 B 是同一个账号，配两个不同的会员"
    for uid in uids:
        _clear_open(cs_mode, bi_client, super_client, uid)

    if ok(bi_client.pending(), "待接入列表")["sessions"]:
        pytest.skip("待接入不为空：新会话会排在它们后面，预期算不准")
    agents = _agents(super_client)
    cands = drain_candidates(agents)
    if len(cands) < 2:
        pytest.skip(f"能接新会话的在线客服只有 {len(cands)} 位，至少要两位在线且没满")
    expected = simulate_assign(agents, 2)
    snapshot = [(a["agentId"], a["activeCount"], a["capacity"]) for a in cands]
    before = scrape() if metrics_urls() else None

    created = []
    try:
        tag = uuid.uuid4().hex[:8]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(_send_once, m, f"{TAG} two-members {tag}") for m in (member, member_b)]
            for f in futs:
                f.result()

        got = []
        for uid in uids:
            s = wait_session(bi_client, uid, lambda x: x["status"] == SESSION_SERVING, wait=10)
            if s is None:
                left = open_sessions(bi_client, uid)
                created.extend(left)
                pytest.fail(f"会员 {uid} 的新接待 10 秒内没分配：{[(x['status'], x.get('agentId')) for x in left]}；"
                            f"开始时的候选客服（agentId, 进行中, 上限）：{snapshot}")
            created.append(s)
            got.append(s["agentId"])

        assert sorted(got) == sorted(expected), (
            f"两条新会话分给了 {sorted(got)}，按负载应分给 {sorted(expected)}；"
            f"开始时的候选客服（agentId, 进行中, 上限）：{snapshot}")
        if expected[0] != expected[1]:
            assert got[0] != got[1], "两位客服负载相同，两条新会话应分给不同的人"
        for a in _agents(super_client):
            assert a["activeCount"] <= a["capacity"], f"客服 {a['agentId']} 超过上限：{a['activeCount']}/{a['capacity']}"
        if before is not None:  # 配了 CS_METRICS_URL：两次分配都记了等待时长（按所有实例求和）
            name = "assistant_assign_wait_seconds_count"
            delta, _ = wait_delta(before, name, 2)  # 经过 Prometheus 时等一个抓取周期
            assert delta >= 2, (f"{name} 只增加了 {delta}，应至少 2。CS_METRICS_URL 要列出 assistant-srv 的全部实例；"
                                "经过 Prometheus 读时可调大 CS_METRICS_LAG_SEC")
    finally:
        agents = _agents(super_client)
        for s in created:
            if s["status"] == SESSION_SERVING:
                try:
                    _end(cs_mode, bi_client, agents, s)
                except Exception:
                    pass
