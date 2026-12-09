"""私人助理分配与自动结束的压测脚本（测试环境，会写大量数据，默认不跑）。2026-12-09 补。

对应任务清单第 5 阶段「压测分配与自动结束」。一批测试会员同时进线，各发一条文字，然后：
1. 统计 CS_CHAT_ACK 的延迟和失败数；
2. 等分配，统计等待接入时长（会话记录的 assignedAt - createdAt）；
3. 检查不变量：
   - 每个会员只有一条未结束接待；
   - 没有客服超过上限；
   - 分到的条数 = min(会员数, 开始时空余名额)（测试环境没有别人同时进线时才严格成立，否则只告警）；
   - 先进线的先分配：还在待接入的接待，创建时间都不早于已分配的；
4. 可选 --timeout-sec：不收尾，等超时，核对这批接待都按超时结束（endReason=2）；
5. 配了 CS_METRICS_URL 时，打印 assistant_sessions_pending、assistant_assign_wait_seconds、
   assistant_session_end_total 的变化。

不带 --timeout-sec 时，最后把分到的接待结束掉（gateway 模式可代任何客服结束；bi 模式只能结束本账号的），
空出的名额会把还在待接入的分出去，脚本会继续结束，直到这批都结束或到 --cleanup-sec。

用法（在 sync-dm-test 根目录）：
    CS_ALLOW_WRITE=1 CS_ALLOW_LOAD=1 .venv/bin/python cs_test/scripts/load_assign.py --members-file members.txt

需要：
- CS_ALLOW_WRITE=1、CS_ALLOW_LOAD=1（两道开关，防止误跑）
- 会员：CS_MEMBER_WS_URL/IM_WS_URL、CS_MEMBER_HTTP_BASE_URL/IM_HTTP_BASE_URL；会员列表文件（--members-file
  或 CS_LOAD_MEMBERS_FILE，每行「userId token」）。会员数就是并发进线数，一个会员同一时间只有一条接待
- 客服：gateway 模式 CS_GATEWAY_BASE_URL + CS_INTERNAL_TOKEN + CS_SUPER_ADMIN_ID（或 CS_ADMIN_ID），
  或 bi 模式 CS_BI_BASE_URL/BI_BASE_URL + 超级管理员的 BI_TOKEN（读客服列表、会话记录）
- 测试环境要有在线客服；空余名额少于会员数时，多出来的会进待接入，这也是要压的场景

输出是一段 JSON 摘要，不含 token、不含消息内容。不变量不成立时退出码为 1。
"""

import argparse
import json
import os
import statistics
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

try:
    from dotenv import load_dotenv

    load_dotenv(os.path.join(ROOT, ".env"))
except ImportError:
    pass

from cs_test.client import BI_PREFIX, GATEWAY_PREFIX, CsBiClient  # noqa: E402
from cs_test.flow_helpers import TAG  # noqa: E402
from cs_test.member_ws import NON_ERR, CsWsClient  # noqa: E402
from cs_test.metrics_scrape import gauge_max, metrics_urls, scrape, total, wait_delta  # noqa: E402
from cs_test.multi_member import (END_TIMEOUT, SESSION_ENDED, SESSION_PENDING, SESSION_SERVING,  # noqa: E402
                                  drain_candidates, load_member_credentials, member_from, records_of)
from cs_test.settings import env, first_env  # noqa: E402


def _super_client():
    if env("CS_GATEWAY_BASE_URL"):
        admin = env("CS_SUPER_ADMIN_ID") or env("CS_ADMIN_ID")
        return CsBiClient(env("CS_GATEWAY_BASE_URL"), prefix=GATEWAY_PREFIX, headers={
            "X-Cs-Internal-Token": env("CS_INTERNAL_TOKEN"), "X-Cs-Admin-Id": admin, "X-Cs-Super-Admin": "1"})
    base = env("CS_BI_BASE_URL") or env("BI_BASE_URL")
    if base and env("BI_TOKEN"):
        return CsBiClient(base, prefix=BI_PREFIX, headers={"X-Chat-admin": env("BI_TOKEN")})
    return None


def _agent_client(admin_id):
    """gateway 模式下以某位客服身份操作；bi 模式返回 None（只能用 BI_TOKEN 本人）。"""
    if not env("CS_GATEWAY_BASE_URL"):
        return None
    return CsBiClient(env("CS_GATEWAY_BASE_URL"), prefix=GATEWAY_PREFIX, headers={
        "X-Cs-Internal-Token": env("CS_INTERNAL_TOKEN"), "X-Cs-Admin-Id": str(admin_id)})


def _agents(client):
    env_ = client.config_agents()
    if env_.code != 0:
        raise SystemExit(f"读客服列表失败 code={env_.code}：需要超级管理员（gateway 模式 CS_SUPER_ADMIN_ID，bi 模式超级管理员的 BI_TOKEN）")
    return env_.data["agents"]


def _pct(vals, p):
    if not vals:
        return None
    vals = sorted(vals)
    return round(vals[min(len(vals) - 1, int(len(vals) * p))], 3)


def _dist(vals):
    return {"n": len(vals), "p50": _pct(vals, 0.5), "p95": _pct(vals, 0.95), "max": round(max(vals), 3) if vals else None,
            "mean": round(statistics.mean(vals), 3) if vals else None}


def _send_one(m, tag, timeout):
    """连 WS、登录、发一条、断开。返回 (uid, ack 秒数, 错误)。错误信息不含 token。"""
    ver = first_env("CS_MEMBER_APP_VERSION", "IM_NEW_APP_VERSION") or "9.9.9"
    ct = int(env("CS_MEMBER_CLIENT_TYPE") or 2)
    ws = CsWsClient(m["ws_url"], m["uid"], m["token"], ct, timeout, app_version=ver, key=m["key"])
    try:
        ws.connect()
        err = ws.login()
        if err != NON_ERR:
            return m["uid"], None, f"login errcode=0x{err:04x}"
        t0 = time.time()
        sent = ws.send_text(f"{TAG} load {tag}")
        dt = time.time() - t0
        if sent["errcode"] != NON_ERR or not sent["seq"]:
            return m["uid"], dt, f"ack errcode=0x{sent['errcode']:04x}"
        return m["uid"], dt, None
    except Exception as e:  # noqa: BLE001 压测要统计失败，不能一条失败就停
        return m["uid"], None, type(e).__name__
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass


def _latest_open_or_new(client, uid, since_ms):
    """会员在 since_ms 之后创建的接待里最新一条（压测前已清掉旧的未结束接待）。"""
    rows = [s for s in records_of(client, uid, size=20) if s.get("createdAt", 0) >= since_ms]
    return max(rows, key=lambda s: s["createdAt"]) if rows else None


def main():
    ap = argparse.ArgumentParser(description="私人助理分配与自动结束压测（测试环境）")
    ap.add_argument("--members-file", default=env("CS_LOAD_MEMBERS_FILE"))
    ap.add_argument("--concurrency", type=int, default=20, help="同时进线的会员数上限（线程数）")
    ap.add_argument("--assign-wait", type=float, default=60, help="等分配的秒数")
    ap.add_argument("--timeout-sec", type=float, default=0,
                    help="测试环境的超时时长（秒）。填了就不收尾，等超时后核对按超时结束")
    ap.add_argument("--scan-sec", type=float, default=30, help="assistant-job 的超时扫描间隔")
    ap.add_argument("--cleanup-sec", type=float, default=120, help="收尾结束接待的最长秒数")
    args = ap.parse_args()

    if env("CS_ALLOW_WRITE") != "1" or env("CS_ALLOW_LOAD") != "1":
        raise SystemExit("压测会写大量数据：设置 CS_ALLOW_WRITE=1 和 CS_ALLOW_LOAD=1 后再跑")
    creds = load_member_credentials(args.members_file)
    if not creds:
        raise SystemExit("没有会员列表：--members-file 或 CS_LOAD_MEMBERS_FILE，每行「userId token」")
    sup = _super_client()
    if sup is None:
        raise SystemExit("没有客服配置：CS_GATEWAY_BASE_URL + CS_INTERNAL_TOKEN，或 CS_BI_BASE_URL + BI_TOKEN")
    gateway = bool(env("CS_GATEWAY_BASE_URL"))

    members = []
    for uid, token in creds:
        m = member_from(uid, token)
        if m is None:
            raise SystemExit("会员 WS、HTTP 地址没配：CS_MEMBER_WS_URL/IM_WS_URL、CS_MEMBER_HTTP_BASE_URL/IM_HTTP_BASE_URL")
        members.append(m)
    uids = [m["uid"] for m in members]
    if len(set(uids)) != len(uids):
        raise SystemExit("会员列表里有重复的 userId")

    problems, warnings = [], []
    # 0. 这批会员不能有未结束的接待（否则消息进旧接待，不触发分配）
    busy = [uid for uid in uids if records_of(sup, uid, SESSION_PENDING) + records_of(sup, uid, SESSION_SERVING)]
    if busy:
        raise SystemExit(f"{len(busy)} 个会员还有未结束的接待（例如 {busy[:5]}），先结束或等超时后再跑")
    agents0 = _agents(sup)
    free0 = sum(a["capacity"] - a["activeCount"] for a in drain_candidates(agents0))
    pend_env = sup.pending()
    pending0 = len(pend_env.data.get("sessions") or []) if pend_env.code == 0 else None
    m0 = scrape() if metrics_urls() else None
    start_ms = int(time.time() * 1000) - 2000  # 留两秒时钟误差

    # 1. 同时进线
    tag = uuid.uuid4().hex[:8]
    t_burst = time.time()
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        results = list(pool.map(lambda m: _send_one(m, tag, 15), members))
    burst_sec = time.time() - t_burst
    ack = [dt for _, dt, err in results if err is None]
    errors = {}
    for _, _, err in results:
        if err:
            errors[err] = errors.get(err, 0) + 1
    ok_uids = [uid for uid, _, err in results if err is None]
    if errors:
        problems.append(f"{sum(errors.values())} 个会员发送失败：{errors}")

    # 2. 等分配
    expect_assigned = min(len(ok_uids), free0)
    deadline = time.time() + args.assign_wait
    sessions = {}
    while True:
        sessions = {uid: _latest_open_or_new(sup, uid, start_ms) for uid in ok_uids}
        assigned = [s for s in sessions.values() if s and s.get("assignedAt")]
        if len(assigned) >= expect_assigned or time.time() >= deadline:
            break
        time.sleep(2)
    missing = [uid for uid, s in sessions.items() if s is None]
    if missing:
        problems.append(f"{len(missing)} 个会员发送成功但没有新接待（例如 {missing[:5]}）")
    assigned = [s for s in sessions.values() if s and s.get("assignedAt")]
    pending = [s for s in sessions.values() if s and s["status"] == SESSION_PENDING]
    wait = [(s["assignedAt"] - s["createdAt"]) / 1000 for s in assigned]
    if len(assigned) != expect_assigned:
        msg = f"分到 {len(assigned)} 条，按开始时的空余名额应分到 {expect_assigned} 条"
        (problems if len(assigned) < expect_assigned else warnings).append(
            msg + ("" if len(assigned) < expect_assigned else "（有客服中途上线或结束了别的接待）"))
    for uid in ok_uids:
        n = len(records_of(sup, uid, SESSION_PENDING) + records_of(sup, uid, SESSION_SERVING))
        if n > 1:
            problems.append(f"会员 {uid} 有 {n} 条未结束接待")
    agents1 = _agents(sup)
    over = [(a["agentId"], a["activeCount"], a["capacity"]) for a in agents1 if a["activeCount"] > a["capacity"]]
    if over:
        problems.append(f"客服超过上限（agentId, 进行中, 上限）：{over}")
    if assigned and pending:
        # 先进先出：还在待接入的不应早于已分配的。createdAt 在事务提交前取，并发进线时会有小交叉，容忍 2 秒
        latest_assigned = max(s["createdAt"] for s in assigned)
        crossed = [s for s in pending if s["createdAt"] < latest_assigned]
        bad = [s for s in crossed if latest_assigned - s["createdAt"] > 2000]
        if bad:
            problems.append(f"有 {len(bad)} 条比已分配的早进线 2 秒以上，却还在待接入（不是先进先出）")
        elif crossed:
            warnings.append(f"{len(crossed)} 条待接入和已分配的创建时间有 2 秒内的交叉（并发进线时允许）")

    summary = {
        "members": len(members), "sent_ok": len(ok_uids), "burst_sec": round(burst_sec, 3),
        "ack_sec": _dist(ack), "free_slots_at_start": free0, "pending_at_start": pending0,
        "assigned": len(assigned), "pending": len(pending), "assign_wait_sec": _dist(wait),
        "agents_after": [(a["agentId"], a["activeCount"], a["capacity"], a["status"]) for a in agents1],
    }

    # 3. 超时或收尾
    batch = {uid: s for uid, s in sessions.items() if s}
    if args.timeout_sec > 0:
        time.sleep(args.timeout_sec + args.scan_sec + 30)
        ended = {"timeout": 0, "agent": 0, "open": 0}
        for uid, s in batch.items():
            now = next((x for x in records_of(sup, uid, size=20) if x["sessionId"] == s["sessionId"]), None)
            if not now or now["status"] != SESSION_ENDED:
                ended["open"] += 1
            elif now["endReason"] == END_TIMEOUT:
                ended["timeout"] += 1
            else:
                ended["agent"] += 1
        summary["after_timeout"] = ended
        if ended["open"]:
            problems.append(f"等过超时后还有 {ended['open']} 条接待没结束")
    else:
        by_agent = {a["agentId"]: a.get("adminId") for a in agents1}
        deadline = time.time() + args.cleanup_sec
        left = dict(batch)
        while left and time.time() < deadline:
            for uid, s in list(left.items()):
                now = next((x for x in records_of(sup, uid, size=20) if x["sessionId"] == s["sessionId"]), None)
                if not now or now["status"] == SESSION_ENDED:
                    left.pop(uid)
                    continue
                if now["status"] == SESSION_SERVING:
                    c = _agent_client(by_agent.get(now["agentId"])) if gateway else None
                    if c is not None:
                        c.end(now["sessionId"])
            if left:
                time.sleep(2)
        summary["left_open_after_cleanup"] = len(left)
        if left and gateway:
            warnings.append(f"收尾后还有 {len(left)} 条没结束（会等超时自动结束）")
        if not gateway:
            warnings.append("bi 模式不能代其他客服结束接待，这批接待会等超时自动结束")

    if m0 is not None:
        # 经过 Prometheus 读时等到分配次数追上（最多 CS_METRICS_LAG_SEC），直读 Pod 时只抓一次
        _, m1 = wait_delta(m0, "assistant_assign_wait_seconds_count", len(assigned))
        summary["metrics"] = {
            "assign_wait_samples_delta": total(m1, "assistant_assign_wait_seconds_count")
            - total(m0, "assistant_assign_wait_seconds_count"),
            "pending_gauge": gauge_max(m1, "assistant_sessions_pending"),
            "end_total_delta": {
                f"{r}/{f}": total(m1, "assistant_session_end_total", reason=r, **{"from": f})
                - total(m0, "assistant_session_end_total", reason=r, **{"from": f})
                for r in ("agent", "timeout") for f in ("serving", "pending")},
        }

    summary["problems"], summary["warnings"] = problems, warnings
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
