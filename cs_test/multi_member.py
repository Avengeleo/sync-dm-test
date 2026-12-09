"""多会员、多客服用例的公共函数（2026-12-09 补；test_14、test_15 和 scripts/load_assign.py 共用）。

会员凭据只从环境变量或本地文件读，不打印 token：
- 第二个会员：CS_MEMBER2_TOKEN / CS_MEMBER2_USER_ID，没配时复用 im_test 的 IM_TOKEN2 / IM_USER_ID2
- 压测会员列表：CS_LOAD_MEMBERS_FILE，每行「userId token」（空格或逗号分隔，# 开头的行忽略）

分配规则照 assistant-srv（store/agent_query.go 的 ListDrainCandidates、biz/drain.go 的 agentHeap）：
在线、已绑定、进行中条数小于上限的客服是候选；每分一条都重新比较，进行中条数少的优先，
相同时绑定早的优先，再相同按 agentId。
"""

import time

from cs_test.client import CsMemberClient
from cs_test.settings import env, first_env, member_http, member_ws_url

AGENT_ONLINE = 1
SESSION_PENDING = 1
SESSION_SERVING = 2
SESSION_ENDED = 3
END_BY_AGENT = 1
END_TIMEOUT = 2


def member_from(uid, token):
    """按 userId 和 token 组一个会员（和 flow_helpers.member 的结构相同），顺带取私人助理公钥。

    缺配置返回 None；/cs/v1/key 失败抛 AssertionError，信息里不带 token。
    """
    url = member_http()[0]
    ws_url = member_ws_url()
    if not (url and ws_url and uid and token):
        return None
    http = CsMemberClient(url, token, uid)
    status, key = http.key()
    if status == 401:  # 2026-12-09 dev 回归：IM_TOKEN2 过期时只看到 HTTP 401，补上该换哪个变量
        raise AssertionError(f"会员 {uid} 的登录态失效（/cs/v1/key 返回 HTTP 401）："
                             "重新登录这个会员，更新 CS_MEMBER2_TOKEN 或 IM_TOKEN2（压测会员则更新列表文件）")
    assert status == 200 and key and key.get("code") == 0, f"会员 {uid} 取 /cs/v1/key 失败: HTTP {status}"
    return {"ws_url": ws_url, "token": token, "uid": int(uid), "key": key, "http": http}


def second_member():
    """第二个测试会员：CS_MEMBER2_* 优先，没配时用 im_test 的 IM_TOKEN2 / IM_USER_ID2。"""
    return member_from(first_env("CS_MEMBER2_USER_ID", "IM_USER_ID2"), first_env("CS_MEMBER2_TOKEN", "IM_TOKEN2"))


def load_member_credentials(path=None):
    """读压测会员列表文件，返回 [(userId, token)]。文件不存在或为空返回 []。"""
    path = path or env("CS_LOAD_MEMBERS_FILE")
    if not path:
        return []
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.replace(",", " ").split()
                if len(parts) >= 2 and parts[0].isdigit():
                    out.append((parts[0], parts[1]))
    except FileNotFoundError:
        return []
    return out


def records_of(client, uid, status=0, size=20):
    """某会员的会话记录（status 为 0 不限），按服务端返回顺序。"""
    params = {"userId": uid, "page": 1, "size": size}
    if status:
        params["status"] = status
    env_ = client.records(**params)
    assert env_.code == 0, f"records(userId={uid}) 失败: code={env_.code}"
    return env_.data.get("sessions") or []


def open_sessions(client, uid):
    """会员未结束的接待（待接入或进行中）。"""
    return records_of(client, uid, SESSION_PENDING) + records_of(client, uid, SESSION_SERVING)


def wait_session(client, uid, pred, wait, interval=1.0, exclude=()):
    """轮询会员的会话记录，返回第一条满足 pred 的（跳过 exclude 里的 sessionId）；超时返回 None。"""
    deadline = time.time() + wait
    while True:
        for s in records_of(client, uid):
            if s["sessionId"] not in exclude and pred(s):
                return s
        if time.time() >= deadline:
            return None
        time.sleep(interval)


def drain_candidates(agents):
    """能接新会话的客服（在线、已绑定、没满），返回副本。"""
    return [dict(a) for a in agents
            if a.get("status") == AGENT_ONLINE and a.get("bound", True) and a.get("activeCount", 0) < a.get("capacity", 0)]


def simulate_assign(agents, n):
    """按服务端的分配规则，算 n 条新会话依次会分给谁。返回 agentId 列表，候选用完后为 None。"""
    cands = drain_candidates(agents)
    out = []
    for _ in range(n):
        cands = [a for a in cands if a["activeCount"] < a["capacity"]]
        if not cands:
            out.append(None)
            continue
        best = min(cands, key=lambda a: (a["activeCount"], a.get("bindTime", 0), a["agentId"]))
        best["activeCount"] += 1
        out.append(best["agentId"])
    return out
