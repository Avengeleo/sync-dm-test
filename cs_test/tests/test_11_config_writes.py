"""F6：客服配置写操作（测试环境黑盒，会写数据，写完还原）。

对应 BI 指南第 10 节、assistant-gateway/handler/config.go、assistant-srv/biz/config.go。

覆盖：
- 昵称和上限：校验被拒（42203、40001），拒绝后数据不变；合法修改后还原。
- 解绑：只验证拒绝口径（40902 有进行中、40903 是组长），不真的解绑。
- 不存在的客服：编辑、解绑都返回 40001，不写库。
- 欢迎语、结束语：校验被拒（40001），拒绝后不变；原样回写幂等。
- 会员侧名称和图标：校验被拒（40001）；原样回写幂等。

不覆盖：
- 真正的绑定、解绑成功：会改变 dev 的客服名单，需要专门的测试账号。
- 「最近操作」：见 test_17_config_oplogs.py（B-10，2026-12-10 补）。
- 组长更换、默认组改名：会改变 dev 的组配置，这里只读。

需要：CS_ALLOW_WRITE=1，超级管理员身份（gateway 模式下用 super_client，bi 模式下 bi_client 即可）。
"""

import uuid

import pytest

from cs_test.client import CS_OK
from cs_test.flow_helpers import TAG, agent, connect, end_quietly, find_session, member, send  # noqa: F401 (fixtures)

pytestmark = [pytest.mark.cs, pytest.mark.cs_write]

CODE_PARAM_INVALID = 40001
CODE_AGENT_CONFIG_BAD = 42203
CODE_AGENT_HAS_SESSIONS = 40902
CODE_LEADER_NO_UNBIND = 40903
UNKNOWN_AGENT_ID = 999999999


def _ok(env_, what):
    if env_.http_status == 404:
        pytest.fail(f"{what}: HTTP 404，该环境没有私人助理配置路由。{env_!r}")
    assert env_.code == CS_OK, f"{what} 失败: {env_!r}"
    return env_.data


@pytest.fixture(scope="module")
def self_agent_id(bi_client):
    """当前登录的客服账号（测试用它作为被编辑的客服）。"""
    me = _ok(bi_client.me(), "客服 me")
    return me["agentId"]


def _agent_row(cfg, agent_id):
    rows = _ok(cfg.get(f"{cfg.prefix}/config/agents"), "客服列表")["agents"]
    for r in rows:
        if r["agentId"] == agent_id:
            return r
    pytest.skip(f"客服 {agent_id} 不在绑定列表里，无法做配置用例")


def _put_agent(cfg, agent_id, nicknames, capacity):
    return cfg.put(f"{cfg.prefix}/config/agents/{agent_id}", json={"nicknames": nicknames, "capacity": capacity})


def _sys_prompts(cfg):
    return _ok(cfg.get(f"{cfg.prefix}/config/sys_prompt"), "欢迎语结束语")["sysPrompts"]


def _client_profile(cfg):
    return _ok(cfg.get(f"{cfg.prefix}/config/client_profile"), "会员侧名称图标")["clientProfile"]


# ── 昵称和上限 ──

def test_nickname_and_capacity_rejections_change_nothing(super_client, self_agent_id, allow_write):
    before = _agent_row(super_client, self_agent_id)
    cap = before["capacity"]
    cases = [
        ({"zh-CN": ""}, cap, CODE_AGENT_CONFIG_BAD, "简体中文昵称必填"),
        ({"en": "only-en"}, cap, CODE_AGENT_CONFIG_BAD, "缺简体中文"),
        ({"zh-CN": "a" * 33}, cap, CODE_AGENT_CONFIG_BAD, "简体中文 33 字（超上限；20 字边界见文件末尾）"),
        ({"zh-CN": "ok", "fr": "x"}, cap, CODE_PARAM_INVALID, "不支持的语言"),
        ({"zh-CN": "ok"}, 0, CODE_AGENT_CONFIG_BAD, "上限为 0"),
    ]
    for nicknames, capacity, want, label in cases:
        r = _put_agent(super_client, self_agent_id, nicknames, capacity)
        assert r.code == want, f"{label}：应返回 {want}，实际 {r!r}"
    after = _agent_row(super_client, self_agent_id)
    assert after["nicknames"] == before["nicknames"], "校验被拒后昵称不该变"
    assert after["capacity"] == before["capacity"], "校验被拒后上限不该变"


def test_nickname_roundtrip_then_restore(super_client, self_agent_id, allow_write):
    before = _agent_row(super_client, self_agent_id)
    orig_nicks = dict(before["nicknames"])
    orig_cap = before["capacity"]
    tag = f"[cs-selftest] {uuid.uuid4().hex[:6]}"
    new_nicks = dict(orig_nicks)
    new_nicks["en"] = tag
    try:
        data = _ok(_put_agent(super_client, self_agent_id, new_nicks, orig_cap), "修改昵称")
        returned = next(r for r in data["agents"] if r["agentId"] == self_agent_id)
        assert returned["nicknames"].get("en") == tag, f"响应里的英文昵称应为新值：{returned['nicknames']}"
        assert returned["capacity"] == orig_cap
        assert _agent_row(super_client, self_agent_id)["nicknames"].get("en") == tag, "列表里应能查到新昵称"
    finally:
        _put_agent(super_client, self_agent_id, orig_nicks, orig_cap)
    restored = _agent_row(super_client, self_agent_id)
    assert restored["nicknames"] == orig_nicks, "还原后昵称应和修改前一致"
    assert restored["capacity"] == orig_cap


# ── 解绑：只验证拒绝，不真的解绑 ──

def test_unbind_blocked_while_serving_40902(super_client, bi_client, self_agent_id, member, agent, allow_write):
    """有进行中会话时解绑返回 40902。先让会员发一条，确认接待在本客服名下，再尝试解绑。"""
    uid = member["uid"]
    ws = connect(member)
    sid = None
    try:
        send(ws, f"{TAG} f6-unbind-guard")
        sid = find_session(agent, uid)["sessionId"]
        row = _agent_row(super_client, self_agent_id)
        assert row["activeCount"] > 0, f"接待在本客服名下，进行中条数应 > 0：{row!r}"
        r = super_client.delete(f"{super_client.prefix}/config/agents/{self_agent_id}")
        assert r.code == CODE_AGENT_HAS_SESSIONS, f"有进行中会话时解绑应返回 40902，实际 {r!r}"
        still = _agent_row(super_client, self_agent_id)
        assert still["bound"] is True, "被拒绝的解绑不该改变绑定状态"
    finally:
        ws.close()
        if sid:
            end_quietly(bi_client, sid)


def test_leader_blocks_unbind_40903_then_restore(super_client, self_agent_id, allow_write):
    """组长不能解绑（40903）。临时把测试客服设为组长，DELETE 被拒后把组长还原。
    组长 ID 为 0 时无法还原（接口里 0 表示不改），这种情况跳过。"""
    row = _agent_row(super_client, self_agent_id)
    if row["activeCount"] > 0:
        pytest.skip("测试客服有进行中会话，会先返回 40902，40903 另行验证")
    group = _ok(super_client.get(f"{super_client.prefix}/config/group"), "默认组")["group"]
    orig_leader = group["leaderAgentId"]
    if not orig_leader:
        pytest.skip("默认组还没有组长，无法还原，不做 40903 用例")
    if orig_leader == self_agent_id:
        r = super_client.delete(f"{super_client.prefix}/config/agents/{self_agent_id}")
        assert r.code == CODE_LEADER_NO_UNBIND, f"组长解绑应返回 40903，实际 {r!r}"
        return
    try:
        upd = super_client.put(f"{super_client.prefix}/config/group",
                               json={"groupName": "", "leaderAgentId": self_agent_id})
        _ok(upd, "设为组长")
        r = super_client.delete(f"{super_client.prefix}/config/agents/{self_agent_id}")
        assert r.code == CODE_LEADER_NO_UNBIND, f"组长解绑应返回 40903，实际 {r!r}"
        assert _agent_row(super_client, self_agent_id)["bound"] is True, "被拒绝的解绑不该改变绑定状态"
    finally:
        restore = super_client.put(f"{super_client.prefix}/config/group",
                                   json={"groupName": "", "leaderAgentId": orig_leader})
        assert restore.code == CS_OK, f"组长还原失败，请人工把组长改回 {orig_leader}：{restore!r}"
        now = _ok(super_client.get(f"{super_client.prefix}/config/group"), "默认组")["group"]
        assert now["leaderAgentId"] == orig_leader, f"组长应还原为 {orig_leader}，实际 {now['leaderAgentId']}"


def test_unbind_guard_without_unbinding(super_client, self_agent_id, allow_write):
    row = _agent_row(super_client, self_agent_id)
    group = _ok(super_client.get(f"{super_client.prefix}/config/group"), "默认组")["group"]
    if row["activeCount"] > 0:
        want = CODE_AGENT_HAS_SESSIONS
    elif group["leaderAgentId"] == self_agent_id:
        want = CODE_LEADER_NO_UNBIND
    else:
        pytest.skip("测试客服既不是组长也没有进行中会话；DELETE 会真的解绑，这里不做")
    r = super_client.delete(f"{super_client.prefix}/config/agents/{self_agent_id}")
    assert r.code == want, f"解绑应被拒绝（{want}），实际 {r!r}"
    assert _agent_row(super_client, self_agent_id)["bound"] is True, "被拒绝的解绑不该改变绑定状态"


# ── 不存在的客服 ──

def test_unknown_agent_rejected(super_client, allow_write):
    r = _put_agent(super_client, UNKNOWN_AGENT_ID, {"zh-CN": "x"}, 1)
    assert r.code == CODE_PARAM_INVALID, f"编辑不存在的客服应返回 40001，实际 {r!r}"
    r = super_client.delete(f"{super_client.prefix}/config/agents/{UNKNOWN_AGENT_ID}")
    assert r.code == CODE_PARAM_INVALID, f"解绑不存在的客服应返回 40001，实际 {r!r}"


# ── 欢迎语、结束语 ──

def test_sys_prompt_rejections_change_nothing(super_client, allow_write):
    before = _sys_prompts(super_client)
    first = before[0]
    cases = [
        ([{"kind": 9, "lang": "zh-CN", "content": "x"}], "文案类型错误"),
        ([{"kind": first["kind"], "lang": "xx", "content": "x"}], "不支持的语言"),
        ([{"kind": first["kind"], "lang": "zh-CN", "content": "x" * 201}], "超过 200 字"),
        ([{"kind": first["kind"], "lang": "zh-CN", "content": "   "}], "简体中文为空"),
        ([], "没有要修改的文案"),
    ]
    for items, label in cases:
        r = super_client.put(f"{super_client.prefix}/config/sys_prompt", json={"sysPrompts": items})
        assert r.code == CODE_PARAM_INVALID, f"{label}：应返回 40001，实际 {r!r}"
    assert _sys_prompts(super_client) == before, "校验被拒后文案不该变"


def test_sys_prompt_roundtrip_idempotent(super_client, allow_write):
    before = _sys_prompts(super_client)
    data = _ok(super_client.put(f"{super_client.prefix}/config/sys_prompt", json={"sysPrompts": before}), "回写文案")
    assert data["sysPrompts"] == before, "原样回写后文案应不变"
    assert _sys_prompts(super_client) == before


# ── 会员侧名称和图标 ──

def test_client_profile_rejections_change_nothing(super_client, allow_write):
    before = _client_profile(super_client)
    icon = before["iconUrl"]
    cases = [
        ({"en": "x"}, icon, "简体中文名称必填"),
        ({"zh-CN": "a" * 33}, icon, "名称超过 32 字"),
        ({"zh-CN": "ok", "fr": "x"}, icon, "不支持的语言"),
        ({"zh-CN": "ok"}, "ftp://example.com/a.png", "图标不是 http(s)"),
    ]
    for names, iconurl, label in cases:
        r = super_client.put(f"{super_client.prefix}/config/client_profile",
                             json={"clientProfile": {"names": names, "iconUrl": iconurl}})
        assert r.code == CODE_PARAM_INVALID, f"{label}：应返回 40001，实际 {r!r}"
    after = _client_profile(super_client)
    assert after["names"] == before["names"] and after["iconUrl"] == before["iconUrl"], "校验被拒后名称和图标不该变"


def test_client_profile_roundtrip_idempotent(super_client, allow_write):
    before = _client_profile(super_client)
    if "zh-CN" not in (before["names"] or {}):
        # 服务端保存时要求简中名称，所以没配简中的状态原样回写一定被拒。这是前置条件没满足，不是接口问题。
        pytest.skip(f"会员侧名称还没配简体中文（当前 names={before['names']}），先在 BI 配好再跑回写用例")
    data = _ok(super_client.put(f"{super_client.prefix}/config/client_profile",
                                json={"clientProfile": {"names": before["names"], "iconUrl": before["iconUrl"]}}),
               "回写名称图标")
    after = data["clientProfile"]
    assert after["names"] == before["names"] and after["iconUrl"] == before["iconUrl"], "原样回写后名称和图标应不变"
    if after["profileVer"] != before["profileVer"]:
        print(f"[F6] 回写后 profileVer {before['profileVer']} -> {after['profileVer']}（会员侧会重新拉取）")


# ── 昵称 20 字边界（sync-dm-im 3e704cd 把服务端上限从 32 改为 20，和需求 B-3、bi-web 一致）──

NICK_20 = "自测昵称" * 5  # 20 个字（按字符数，不按字节）
NICK_21 = NICK_20 + "长"


def test_nickname_limit_twenty_chars(super_client, self_agent_id, allow_write):
    """简中 20 字能保存，21 字被拒（42203）且不改数据；英文同样按 20 字。结束时还原昵称。

    dev 没部署 3e704cd 时服务端还是 32 字：21 字会被接受，用例失败，但 finally 会把昵称还原。
    """
    before = _agent_row(super_client, self_agent_id)
    orig_nicks = dict(before["nicknames"])
    orig_cap = before["capacity"]
    try:
        nicks20 = dict(orig_nicks)
        nicks20["zh-CN"] = NICK_20
        data = _ok(_put_agent(super_client, self_agent_id, nicks20, orig_cap), "简中 20 字")
        returned = next(r for r in data["agents"] if r["agentId"] == self_agent_id)
        assert returned["nicknames"].get("zh-CN") == NICK_20, f"20 字应原样保存：{returned['nicknames']}"

        for lang, value in (("zh-CN", NICK_21), ("en", "a" * 21)):
            nicks21 = dict(nicks20)
            nicks21[lang] = value
            r = _put_agent(super_client, self_agent_id, nicks21, orig_cap)
            assert r.code == CODE_AGENT_CONFIG_BAD, (
                f"{lang} 21 字应返回 {CODE_AGENT_CONFIG_BAD}，实际 {r!r}（若被接受，多半是服务端还是 32 字上限，未部署 3e704cd）")
            assert _agent_row(super_client, self_agent_id)["nicknames"] == nicks20, f"{lang} 21 字被拒后昵称不该变"
    finally:
        _put_agent(super_client, self_agent_id, orig_nicks, orig_cap)
    restored = _agent_row(super_client, self_agent_id)
    assert restored["nicknames"] == orig_nicks, "还原后昵称应和修改前一致"
    assert restored["capacity"] == orig_cap
