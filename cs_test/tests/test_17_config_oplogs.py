"""B-10：客服配置页的「最近操作」（只读用例默认执行；写用例要 CS_ALLOW_WRITE=1）。

接口：GET /cs/admin/v1/config/oplogs?limit=N → data {"logs": [...]}
（bi 模式经 bi-api 反代 /admin/cs/admin/v1/...，bi-api 不用改）。
对应 sync-dm-im 0c91258：assistant-srv 的 Oplogs 和 assistant-gateway 的 RegisterOplogs。
需求：v1.9 原型「BI · 客服配置」第 9 点，分配、结束、改文案、上下线、绑定和解绑会记在这里。

口径（assistant-gateway/handler/oplogs.go、im-common/proto/assistantsrv/assistant_gateway.proto 的 CsOplog）：
- 按 createTime 倒序；limit 不传或为 0 取 50 条，超过 200 按 200；limit 不是非负 32 位整数返回 40001。
- 权限同客服配置：只给超级管理员，否则 40305。
- 每条：id、opType（1～13）、operatorType（1 客服本人、2 管理员、3 系统且 operatorId 为 0）、
  targetType（1～5）、targetId、detail（JSON 对象，只有变更前后的值，不含消息正文）、createTime（毫秒）。
- 分配（1）、手动结束（2）、超时结束（3）的 detail 带 sessionId。

写用例：改一次当前客服的英文昵称再还原，「最近操作」里应多出两条「修改昵称或上限」（opType 8），
操作人是管理员（operatorType 2），对象是这位客服（targetType 2、targetId 为客服 ID）。

dev 部署含 0c91258 的 develop（sync-dm-im d1b5d84 或之后）之前，这里会 404 失败。
"""

import re
import time
import uuid

import pytest

from cs_test.client import CS_OK

pytestmark = [pytest.mark.cs]

CODE_PARAM_INVALID = 40001
CODE_NO_CONFIG_AUTH = 40305
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
NOT_DEPLOYED = "HTTP 404：该环境没有 /config/oplogs 路由（assistant-gateway 未部署 B-10，即 sync-dm-im 0c91258）"

OP_UPDATE_AGENT = 8          # 修改昵称或上限
OPERATOR_AGENT, OPERATOR_ADMIN, OPERATOR_SYSTEM = 1, 2, 3
TARGET_AGENT = 2
SESSION_OPS = {1, 2, 3}      # 分配、手动结束、超时结束：detail 带 sessionId
# detail 只记变更前后的值；出现这些键说明把消息正文写进了操作日志
BODY_KEYS = {"body", "content", "text", "plain", "msg", "message"}
HEX24 = re.compile(r"^[0-9a-f]{24}$")


def _oplogs(client, limit=None, auth=True):
    params = None if limit is None else {"limit": limit}
    return client.get(f"{client.prefix}/config/oplogs", params=params, auth=auth)


def _ok_logs(env_, what):
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code == CS_OK, f"{what} 失败: {env_!r}"
    data = env_.data
    assert isinstance(data, dict) and isinstance(data.get("logs"), list), f"{what}：data 应为 {{'logs': [...]}}，实际 {data!r}"
    return data["logs"]


def _body_keys(obj, path="detail"):
    """递归找 detail 里像消息正文的键，返回它们的路径。"""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in BODY_KEYS:
                found.append(f"{path}.{k}")
            found += _body_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += _body_keys(v, f"{path}[{i}]")
    return found


def _check_log(log):
    """单条日志的字段和取值范围。"""
    for key, typ in (("id", str), ("opType", int), ("operatorType", int), ("operatorId", int),
                     ("targetType", int), ("targetId", int), ("detail", dict), ("createTime", int)):
        assert isinstance(log.get(key), typ), f"{key} 应为 {typ.__name__}：{log!r}"
    assert HEX24.match(log["id"]), f"id 应为 24 位十六进制：{log!r}"
    assert 1 <= log["opType"] <= 13, f"opType 超出 1～13：{log!r}"
    assert log["operatorType"] in (OPERATOR_AGENT, OPERATOR_ADMIN, OPERATOR_SYSTEM), f"operatorType 超出 1～3：{log!r}"
    if log["operatorType"] == OPERATOR_SYSTEM:
        assert log["operatorId"] == 0, f"系统操作的 operatorId 应为 0：{log!r}"
    else:
        assert log["operatorId"] > 0, f"客服、管理员操作应带 BI 账号 ID：{log!r}"
    assert 1 <= log["targetType"] <= 5, f"targetType 超出 1～5：{log!r}"
    assert log["createTime"] > 1_600_000_000_000, f"createTime 应为毫秒时间戳：{log!r}"
    if log["opType"] in SESSION_OPS:
        assert HEX24.match(str(log["detail"].get("sessionId", ""))), f"分配、结束的 detail 应带 sessionId：{log!r}"
    leaked = _body_keys(log["detail"])
    assert not leaked, f"detail 不应含消息正文，出现了 {leaked}：{log!r}"


# ── 只读 ──

def test_oplogs_default_list(super_client):
    """不带 limit：最多 50 条，字段齐全、取值在范围内、按时间倒序、id 不重复。"""
    logs = _ok_logs(_oplogs(super_client), "最近操作")
    assert len(logs) <= DEFAULT_LIMIT, f"不带 limit 最多 {DEFAULT_LIMIT} 条，实际 {len(logs)}"
    if not logs:
        pytest.skip("该环境还没有任何操作日志，只核对了返回格式；跑一次 CS_ALLOW_WRITE=1 的写用例后再跑")
    for log in logs:
        _check_log(log)
    times = [log["createTime"] for log in logs]
    assert times == sorted(times, reverse=True), f"应按 createTime 倒序：{times}"
    ids = [log["id"] for log in logs]
    assert len(ids) == len(set(ids)), "同一次查询里 id 不应重复"


@pytest.mark.parametrize("limit,most", [(1, 1), (0, DEFAULT_LIMIT), (MAX_LIMIT + 300, MAX_LIMIT)])
def test_oplogs_limit(super_client, limit, most):
    """limit=1 最多 1 条；limit=0 按 50；超过 200 按 200。"""
    logs = _ok_logs(_oplogs(super_client, limit), f"最近操作 limit={limit}")
    assert len(logs) <= most, f"limit={limit} 最多 {most} 条，实际 {len(logs)}"


@pytest.mark.parametrize("bad", ["-1", "abc", "99999999999"])
def test_oplogs_bad_limit_rejected(super_client, bad):
    env_ = _oplogs(super_client, bad)
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code == CODE_PARAM_INVALID, f"limit={bad!r} 应返回 {CODE_PARAM_INVALID}，实际 {env_!r}"


def test_oplogs_without_auth_rejected(anon_client):
    env_ = _oplogs(anon_client, auth=False)
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code != CS_OK, f"未登录应被拒绝，实际拿到成功响应: {env_!r}"


def test_oplogs_requires_super_admin(cs_mode, request):
    """不是超级管理员返回 40305。

    gateway 模式：用不带超级管理员头的客服客户端（bi_client）。
    bi 模式：超级管理员由 bi-api 按 BI 账号决定，借用非客服账号（CS_NON_AGENT_BI_TOKEN）；
    它恰好是超级管理员时跳过。
    """
    if cs_mode == "gateway":
        client = request.getfixturevalue("bi_client")
    else:
        client = request.getfixturevalue("non_agent_client")
    env_ = _oplogs(client)
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    if cs_mode == "bi" and env_.code == CS_OK:
        pytest.skip("CS_NON_AGENT_BI_TOKEN 这个账号是超级管理员，换一个非超级管理员的账号再跑")
    assert env_.code == CODE_NO_CONFIG_AUTH, f"非超级管理员应返回 {CODE_NO_CONFIG_AUTH}，实际 {env_!r}"


# ── 写：改昵称再还原，最近操作里能看到 ──

def _agent_row(cfg, agent_id):
    env_ = cfg.get(f"{cfg.prefix}/config/agents")
    assert env_.code == CS_OK, f"客服列表失败: {env_!r}"
    for r in env_.data["agents"]:
        if r["agentId"] == agent_id:
            return r
    pytest.skip(f"客服 {agent_id} 不在绑定列表里，无法做写用例")


def _put_agent(cfg, agent_id, nicknames, capacity):
    return cfg.put(f"{cfg.prefix}/config/agents/{agent_id}", json={"nicknames": nicknames, "capacity": capacity})


def _nick_en(log, side):
    nick = log["detail"].get("nicknames", {}).get(side) or {}
    return nick.get("en") if isinstance(nick, dict) else None


@pytest.mark.cs_write
def test_nickname_edit_shows_in_oplogs(super_client, bi_client, cs_mode, allow_write):
    """改英文昵称再还原：最近操作里有两条 opType 8，管理员操作、对象是这位客服，还原那条在前。"""
    me = bi_client.me()
    assert me.code == CS_OK, f"客服 me 失败: {me!r}"
    agent_id = me.data["agentId"]
    before = _agent_row(super_client, agent_id)
    orig_nicks, orig_cap = dict(before["nicknames"]), before["capacity"]
    tag = f"[cs-selftest] {uuid.uuid4().hex[:6]}"
    started = int(time.time() * 1000)
    try:
        r = _put_agent(super_client, agent_id, dict(orig_nicks, en=tag), orig_cap)
        assert r.code == CS_OK, f"修改昵称失败: {r!r}"
    finally:
        restore = _put_agent(super_client, agent_id, orig_nicks, orig_cap)
    assert restore.code == CS_OK, f"还原昵称失败（请到 BI 手动改回）: {restore!r}"

    logs = _ok_logs(_oplogs(super_client, DEFAULT_LIMIT), "最近操作")
    mine = [log for log in logs
            if log["opType"] == OP_UPDATE_AGENT and log["targetType"] == TARGET_AGENT and log["targetId"] == agent_id]
    edit = next((log for log in mine if _nick_en(log, "to") == tag), None)
    back = next((log for log in mine if _nick_en(log, "from") == tag), None)
    assert edit, f"最近 {DEFAULT_LIMIT} 条里没有「改成 {tag}」的记录（opType 8、targetId {agent_id}）：{mine!r}"
    assert back, f"最近 {DEFAULT_LIMIT} 条里没有「从 {tag} 改回」的记录：{mine!r}"
    for log in (edit, back):
        _check_log(log)
        assert log["operatorType"] == OPERATOR_ADMIN, f"配置页改昵称应记为管理员操作：{log!r}"
        if cs_mode == "bi":
            # bi 模式 super_client 就是 bi_client，操作人和被改的客服是同一个 BI 账号
            assert log["operatorId"] == agent_id, f"操作人应为当前 BI 账号 {agent_id}：{log!r}"
        assert log["createTime"] >= started - 60_000, f"createTime 早于本次操作，可能取到了旧记录：{log!r}"
    assert logs.index(back) < logs.index(edit), "倒序：还原那条应排在修改那条前面"
    # 服务端会去掉空昵称，原来没有英文昵称时两边都按「没有」比较
    orig_en = orig_nicks.get("en") or None
    assert (_nick_en(edit, "from") or None) == orig_en, f"修改那条的 from 应为原英文昵称：{edit['detail']!r}"
    assert (_nick_en(back, "to") or None) == orig_en, f"还原那条的 to 应为原英文昵称：{back['detail']!r}"
