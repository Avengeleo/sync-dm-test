"""超时自动结束（流程 F3，验收 13、14；测试环境黑盒，会写数据，默认不跑）。2026-12-09 补。

步骤：会员发一条文字 → 找到这位会员未结束的接待 → 双方都不说话，等超时 → 会话记录里这条接待
变为已结束、结束方式是超时（endReason=2）、不是客服结束的 → 会员历史里有结束语（sysCode=2）
→ 会员再发，进新接待。配了 CS_METRICS_URL 时，再核对 assistant_session_end_total{reason="timeout"} 增加。

超时由 assistant-job 扫描（timeout_scan_interval，默认 30 秒），时长是 assistant-job 的 session_timeout
（默认 10 分钟，须和 assistant-srv 的 cs.session.timeout 一致）。默认配置下这条用例要等十一二分钟，
建议在测试环境把两边都调短（例如 1m）后再跑，并把实际值填到下面的环境变量里。

需要：
- CS_RUN_TIMEOUT=1、CS_ALLOW_WRITE=1
- 会员：同 test_07（CS_MEMBER_* 或 IM_*）；客服：同 test_02（读会话记录用，任意客服或管理员账号）
- CS_SESSION_TIMEOUT_SEC：测试环境的超时时长，秒，默认 600
- CS_TIMEOUT_SCAN_SEC：assistant-job 的扫描间隔，秒，默认 30
可选：CS_METRICS_URL（assistant-srv 的 /metrics，多个实例逗号分隔）

注意：等待期间别在 BI 回复这位会员，也别用这个会员发消息，否则超时时间会重新算或被手动结束。
结束前是进行中还是待接入都算（F3「进行中和待接入都自动结束」），断言信息里会写明是哪一种。
"""

import time
import uuid

import pytest

from cs_test.flow_helpers import TAG, connect, member, send  # noqa: F401  member 是 fixture
from cs_test.member_codec import CS_SYS_CODE
from cs_test.metrics_scrape import metrics_urls, scrape, wait_delta
from cs_test.multi_member import (END_TIMEOUT, SESSION_ENDED, SESSION_PENDING, SESSION_SERVING,
                                  open_sessions, records_of, wait_session)
from cs_test.settings import env

pytestmark = pytest.mark.skipif(env("CS_RUN_TIMEOUT") != "1",
                                reason="超时用例要等满超时时长，设置 CS_RUN_TIMEOUT=1 后再跑")

_FROM = {SESSION_PENDING: "pending", SESSION_SERVING: "serving"}


def _timeout_sec():
    return float(env("CS_SESSION_TIMEOUT_SEC") or 600)


def _scan_sec():
    return float(env("CS_TIMEOUT_SCAN_SEC") or 30)


def _by_id(client, uid, session_id):
    for s in records_of(client, uid, size=50):
        if s["sessionId"] == session_id:
            return s
    return None


def test_session_ends_by_timeout(member, bi_client):
    uid = member["uid"]
    timeout, scan = _timeout_sec(), _scan_sec()
    use_metrics = bool(metrics_urls())
    before = scrape() if use_metrics else None

    ws = connect(member)
    try:
        sent = send(ws, f"{TAG} timeout {uuid.uuid4().hex[:8]}")
    finally:
        ws.close()
    sent_at = time.time()

    # 1. 这条消息落在哪条接待上（可能是之前没结束的那条，超时从这条消息起重新算）
    sess = wait_session(bi_client, uid, lambda s: s["status"] in (SESSION_PENDING, SESSION_SERVING), wait=10)
    assert sess is not None, f"会员 {uid} 发消息后，会话记录里没有未结束的接待"
    sid, from_status = sess["sessionId"], sess["status"]

    # 2. 等超时：时长 + 一个扫描周期 + 余量
    deadline = sent_at + timeout + scan + 30
    got = None
    while time.time() < deadline:
        got = _by_id(bi_client, uid, sid)
        if got and got["status"] == SESSION_ENDED:
            break
        time.sleep(5)
    assert got and got["status"] == SESSION_ENDED, (
        f"接待 {sid}（结束前 {_FROM.get(from_status)}）在 {timeout + scan + 30:.0f} 秒内没有结束："
        f"status={got and got['status']}。检查 assistant-job 是否在跑、session_timeout 是否和 CS_SESSION_TIMEOUT_SEC 一致")
    assert got["endReason"] == END_TIMEOUT, (
        f"接待 {sid} 的结束方式是 {got['endReason']}，应为超时（2）；等待期间可能有人在 BI 手动结束了")
    assert not got.get("endedByAgent"), f"超时结束不应记客服：endedByAgent={got.get('endedByAgent')}"
    if got.get("lastTalkAt") and got.get("endedAt"):
        idle = (got["endedAt"] - got["lastTalkAt"]) / 1000
        assert idle >= timeout - 1, f"最后一条消息之后只过了 {idle:.0f} 秒就结束了，超时时长是 {timeout:.0f} 秒"

    # 3. 结束语（后台配了简中结束语才写，见 CASES.md 4.3）
    status, page = member["http"].msg_by_seq(base_seq=sent["seq"], count=30, direction=1)
    assert status == 200 and page["code"] == 0, f"by_seq 失败: HTTP {status} code={page and page.get('code')}"
    ends = [m for m in page.get("msgs") or [] if m.get("sysCode") == CS_SYS_CODE["CS_SYS_END"]]
    assert ends, "超时结束后会员历史里没有结束语（sysCode=2）。后台没配简中结束语时服务端不写，先在 BI 配好再跑"

    # 4. 指标：超时结束计数增加（结束可能发生在任意实例上，按所有实例求和）
    if use_metrics:
        label = {"reason": "timeout", "from": _FROM.get(from_status, "serving")}
        delta, _ = wait_delta(before, "assistant_session_end_total", 1, **label)  # 经过 Prometheus 时等一个抓取周期
        assert delta >= 1, (f"assistant_session_end_total{label} 没有增加（{delta}）。"
                            "CS_METRICS_URL 要列出 assistant-srv 的全部实例；经过 Prometheus 读时可调大 CS_METRICS_LAG_SEC")

    # 5. 结束后会员再发，进新接待（验收 13）
    ws = connect(member)
    try:
        send(ws, f"{TAG} after-timeout {uuid.uuid4().hex[:8]}")
    finally:
        ws.close()
    new = wait_session(bi_client, uid, lambda s: s["status"] in (SESSION_PENDING, SESSION_SERVING),
                       wait=10, exclude={sid})
    assert new is not None, "超时结束后会员再发消息，没有新建接待"
    assert len(open_sessions(bi_client, uid)) == 1, "同一会员只能有一条未结束接待"
    # 新接待不收尾：超时调短后它会自己结束；分给本客服的话顺手结束，免得占名额
    me = bi_client.me()
    if me.code == 0 and new.get("agentId") and new["agentId"] == (me.data or {}).get("agentId"):
        try:
            bi_client.end(new["sessionId"])
        except Exception:
            pass
