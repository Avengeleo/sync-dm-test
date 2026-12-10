"""群消息按 msgId 去重自测(配套 sync-dm-im fix/group-msg-dedup,dev 走 develop f5a4b23)。

背景(2026-12-10 生产):iOS 重连后 1 毫秒内把同一 msgId 的 0x2001 发了 3 帧,
group-srv 每帧都写 Kafka,group-job 处理 3 遍,离线成员收到 3 次推送、离线表存了 3 份。
修复:group-srv onGroupMsg 用 Redis SETNX(群+发送者+msgId,10 分钟)去重,
重复帧不再投递,直接回首次 sendtime 的成功 ACK;投递失败会删标记,允许重发。

用例(都会往 IM_GROUP_ID 真实群发 [selftest] 文本,别用生产大群):
  1. 同一 msgId 连发 3 帧 → 3 个 ACK 都成功且 sendtime 相同;在线成员 B 只收到 1 次下行
  2. 先正常发一条,过几秒用同一 msgId 重发 → ACK 成功、sendtime 不变;B 不再收到
  3. 回归:连发 3 条不同 msgId → B 每条都收到 1 次(去重不能误伤)
  4. 离线:同一 msgId 连发 3 帧 → 离线成员 B 只拉到 1 份(修复前是 3 份)
  5. 发送者 A 自己的另一端每条只该收到 1 次——目前收到 2 次,是 group-job 的老问题,标 xfail

为什么在线收方用第二账号 B,不用 A 的另一端(2026-12-10 dev 实测踩到):
group-job 给发送者的其他端推了两遍——dealMsgOwner 推一遍,普通成员循环又推一遍
(group_job.go,2025-08 e0c1694 起;之前 dealMsgOwner 收的是切片值,追加不生效)。
所以 A 的另一端每条消息恒收 2 次,拿它计数分不清是去重失效还是这个老问题。
B 只走普通成员循环,每条 1 次。

在线用例先发探针、等收方在线收到再开始(2026-12-10 第二次实测踩到):
group-job 判断成员在不在线看的是进程内缓存,靠登录/断开事件异步更新
(im-common mem_cache/user/monitor)。收方刚登录就发的群消息可能被当成离线处理,
收方收到 0 次、改进离线表。探针消息只用来确认在线,不参与计数。

部署前跑:1、2、4 应失败(B 收到/拉到 3 份),3 通过。
部署 dm-im group-srv 后:1–4 通过,5 为 xfailed(group-job 修好后会变 XPASS)。

需要的 .env:
  IM_WS_URL / IM_USER_ID / IM_TOKEN   发送端 A(clientType=IM_CLIENT_TYPE,默认 2=Web)
  IM_GROUP_ID                         A、B 都在的测试群
  IM_USER_ID2 / IM_TOKEN2             第二账号 B:用例 1–3 在线收(App 端)、用例 4 离线拉。
                                      token 过期时 1–3 会因登录失败 skip、4 报 HTTP 401
  IM_HTTP_BASE_URL                    用例 4 离线拉取
  IM_CLIENT_TYPE_B                    用例 5:A 账号第二条连接的端类型,须 ≠ IM_CLIENT_TYPE(默认 0=App)

运行:pytest im_test/tests/test_18_group_msg_dedup.py -v -s

iOS 推送合并(ipush apns_collapse_id)无法用 WS/HTTP 断言:跑完用例 4 后看 dev 的 ipush 日志,
搜用例打印的 msgId,`request Info` 里应带 "apns_collapse_id":"<msgId>"(需 B 有 iOS 推送 token)。
"""

import time
import uuid

import pytest

from im_test import proto_min
from im_test.client import ImWsClient, NON_ERR, GROUP_CHAT, GROUP_CHAT_ACK, GROUP_DELIVER

BURST = 3              # 生产现场是 3 帧
ACK_TIMEOUT = 10       # 收齐 ACK 的总等待
DELIVER_WINDOW = 8     # 观察在线下行的窗口:正常 1~2 秒到,重复下行也在这之内
OFFLINE_WAIT = 8       # 离线用例:发完先等 group-job 处理完再拉
OFFLINE_SETTLE = 6     # 首次拉到后再继续拉一会儿,把晚到的重复行也算上
OFFLINE_TIMEOUT = 45
PROBE_ATTEMPTS = 5     # 探针最多发几条
PROBE_WAIT = 3         # 每条探针等收方多久


@pytest.fixture
def group_id(im_config):
    gid = im_config.get("group_id")
    if not gid:
        pytest.skip("未配置 IM_GROUP_ID,跳过群消息去重用例")
    return int(gid)


@pytest.fixture
def member_b(im_config, logged_in_client, group_id):
    """第二账号 B 的在线连接(App 端,clientType=0),作在线收方。B 须是 IM_GROUP_ID 的成员。
    登录后先等 group-job 把 B 当成在线(见 _wait_online)再交给用例。"""
    uid2, tok2 = im_config.get("user_id2"), im_config.get("token2")
    if not uid2 or not tok2:
        pytest.skip("未配置 IM_USER_ID2 / IM_TOKEN2(第二账号 B),跳过")
    b = ImWsClient(im_config["url"], uid2, tok2, 0, im_config["timeout"],
                   app_version=im_config["new_app_version"])
    try:
        b.connect()
    except Exception as e:
        pytest.skip(f"B({uid2}) WebSocket 连接失败:{e}")
    err = b.login()
    if err != NON_ERR:
        b.close()
        pytest.skip(f"B({uid2}) 登录失败 nErr=0x{err:04x}(多半是 IM_TOKEN2 过期)")
    try:
        _wait_online(logged_in_client, b, group_id)
    except BaseException:
        b.close()
        raise
    yield b
    b.close()


def _text(tag):
    return f"[selftest] dedup-{tag}-" + uuid.uuid4().hex[:8]


def _send_frames(client, group_id, msg_id, content, n):
    """同一 msgId 的 0x2001 连发 n 帧,不等 ACK(模拟客户端重连后的连发)。"""
    body = proto_min.mes_grp_chat(group_id, msg_id, content)
    for _ in range(n):
        client.send_no_ack(GROUP_CHAT, body)


def _collect_acks(client, n, timeout=ACK_TIMEOUT):
    """收 n 个群聊 ACK(0x2002 GroupChatAck: sMsgId=3 sendtime=4 errcode=5)。"""
    acks = []
    deadline = time.time() + timeout
    while len(acks) < n:
        remain = deadline - time.time()
        if remain < 0.2:  # _recv_until 把 0 当成"用默认超时",这里提前退出
            break
        try:
            body = client.recv_deliver(GROUP_CHAT_ACK, timeout=remain)
        except TimeoutError:
            break
        f = proto_min.decode(body)
        mid = f.get(3, b"")
        acks.append({
            "msg_id": mid.decode() if isinstance(mid, bytes) else "",
            "sendtime": f.get(4, 0),
            "errcode": f.get(5, 0),
        })
    return acks


def _count_delivers(client, msg_ids, window=DELIVER_WINDOW):
    """在 window 秒内读群下行 0x2004,按 msgId 计数(其他人的群消息忽略)。"""
    counts = {m: 0 for m in msg_ids}
    deadline = time.time() + window
    while True:
        remain = deadline - time.time()
        if remain < 0.2:
            break
        try:
            body = client.recv_deliver(GROUP_DELIVER, timeout=remain)
        except TimeoutError:
            break
        d = proto_min.parse_group_deliver(body)
        if d["msg_id"] in counts:
            counts[d["msg_id"]] += 1
    return counts


def _wait_any_deliver(client, msg_ids, timeout):
    """等 msg_ids 里任意一条的群下行,收到返回 True,超时返回 False。"""
    deadline = time.time() + timeout
    while True:
        remain = deadline - time.time()
        if remain < 0.2:
            return False
        try:
            body = client.recv_deliver(GROUP_DELIVER, timeout=remain)
        except TimeoutError:
            return False
        if proto_min.parse_group_deliver(body)["msg_id"] in msg_ids:
            return True


def _wait_online(sender, receiver, group_id):
    """发探针消息,直到 receiver 在线收到其中一条,确认 group-job 已经把它当成在线。

    group-job 的成员在线状态靠登录/断开事件异步更新,receiver 刚登录就发的群消息
    可能被当成离线处理(receiver 收到 0 次)。探针的 ACK 在这里收掉,不影响用例计数。"""
    probes = set()
    for _ in range(PROBE_ATTEMPTS):
        probe = uuid.uuid4().hex
        probes.add(probe)
        _send_frames(sender, group_id, probe, _text("probe"), 1)
        acks = _collect_acks(sender, 1)
        assert acks and acks[0]["errcode"] == NON_ERR, f"探针发送失败:{acks}"
        if _wait_any_deliver(receiver, probes, PROBE_WAIT):
            return
    pytest.fail(f"发了 {PROBE_ATTEMPTS} 条探针,收方 {receiver.user_id} 一条都没在线收到"
                f"(不在 IM_GROUP_ID 群里?)")


def _count_offline_rows(http_b, group_id, msg_id):
    """统计 B 离线拉到该 msgId 的份数。

    /offline/v1/group/pull 只返回未拉取的行,返回后即标记已拉,所以每行只会被拉到一次:
    多次拉取的结果累加 = 离线表里该 msgId 的行数。先等 group-job 处理完再拉,
    减少"行在查询和标记之间才插入、被标记却没返回"的漏计。"""
    time.sleep(OFFLINE_WAIT)
    total = 0
    deadline = time.time() + OFFLINE_TIMEOUT
    while time.time() < deadline:
        code, rows = http_b.group_pull(group_id, client_type="0", limit=50)
        assert code == 200, f"群离线拉取 HTTP {code}(401 多半是 IM_TOKEN2 过期)"
        n = sum(1 for r in rows if r["msg_id"] == msg_id)
        if n and total == 0:
            deadline = min(deadline, time.time() + OFFLINE_SETTLE)
        total += n
        time.sleep(1)
    return total


@pytest.mark.write
def test_dup_frames_delivered_once(logged_in_client, member_b, group_id):
    """同一 msgId 连发 3 帧:3 个 ACK 都成功且 sendtime 相同,在线成员 B 只收到 1 次下行。"""
    a, b = logged_in_client, member_b
    msg_id = uuid.uuid4().hex
    print(f"\n[dedup] msgId={msg_id}")

    _send_frames(a, group_id, msg_id, _text("burst"), BURST)

    acks = _collect_acks(a, BURST)
    assert len(acks) == BURST, f"应收到 {BURST} 个 ACK,实际 {len(acks)}:{acks}"
    for ack in acks:
        assert ack["errcode"] == NON_ERR, f"重复帧也应回成功 ACK,实际 errcode=0x{ack['errcode']:04x}"
        assert ack["msg_id"] == msg_id, f"ACK 的 sMsgId 应为原 msgId,实际 {ack['msg_id']}"
    sendtimes = {ack["sendtime"] for ack in acks}
    assert len(sendtimes) == 1, f"重复帧的 ACK 应带首次的 sendtime,实际 {sorted(sendtimes)}"

    counts = _count_delivers(b, [msg_id])
    assert counts[msg_id] == 1, (
        f"B 应只收到 1 次下行,实际 {counts[msg_id]} 次"
        f"(0 = B 不在群里;3 = group-srv 去重没生效,确认 dev 已发 develop 版 group-srv)")


@pytest.mark.write
def test_resend_same_msgid_not_redelivered(logged_in_client, member_b, group_id):
    """正常发一条,几秒后用同一 msgId 重发(模拟 ACK 丢了客户端重发):ACK 成功、sendtime 不变,不再投递。"""
    a, b = logged_in_client, member_b
    msg_id = uuid.uuid4().hex
    content = _text("resend")
    print(f"\n[dedup] msgId={msg_id}")

    _send_frames(a, group_id, msg_id, content, 1)
    first = _collect_acks(a, 1)
    assert first and first[0]["errcode"] == NON_ERR, f"首次发送应成功,实际 {first}"
    assert _count_delivers(b, [msg_id])[msg_id] == 1, "首次发送 B 应收到 1 次下行"

    _send_frames(a, group_id, msg_id, content, 1)
    again = _collect_acks(a, 1)
    assert again and again[0]["errcode"] == NON_ERR, f"重发应回成功 ACK,实际 {again}"
    assert again[0]["sendtime"] == first[0]["sendtime"], (
        f"重发的 ACK 应沿用首次 sendtime {first[0]['sendtime']},实际 {again[0]['sendtime']}")
    assert _count_delivers(b, [msg_id])[msg_id] == 0, "重发不应再次投递"


@pytest.mark.write
def test_distinct_msgids_all_delivered(logged_in_client, member_b, group_id):
    """回归:连发 3 条不同 msgId,B 每条都收到 1 次,去重不能误伤。"""
    a, b = logged_in_client, member_b
    msg_ids = [uuid.uuid4().hex for _ in range(BURST)]
    for mid in msg_ids:
        _send_frames(a, group_id, mid, _text("distinct"), 1)

    acks = _collect_acks(a, BURST)
    assert len(acks) == BURST, f"应收到 {BURST} 个 ACK,实际 {len(acks)}:{acks}"
    assert all(ack["errcode"] == NON_ERR for ack in acks), f"ACK 应全部成功:{acks}"
    assert {ack["msg_id"] for ack in acks} == set(msg_ids), "每条消息各有一个 ACK"

    counts = _count_delivers(b, msg_ids)
    assert all(c == 1 for c in counts.values()), f"每条消息 B 都应收到 1 次:{counts}"


@pytest.mark.write
def test_dup_frames_stored_once_offline(logged_in_client, offline_http_b, group_id):
    """同一 msgId 连发 3 帧:离线成员 B 只拉到 1 份(修复前离线表存 3 份,推送也是 3 次)。"""
    a = logged_in_client
    msg_id = uuid.uuid4().hex
    print(f"\n[dedup] msgId={msg_id}(用它到 dev ipush 日志里查 apns_collapse_id)")

    _send_frames(a, group_id, msg_id, _text("offline"), BURST)
    acks = _collect_acks(a, BURST)
    assert len(acks) == BURST and all(ack["errcode"] == NON_ERR for ack in acks), f"ACK 应全部成功:{acks}"

    n = _count_offline_rows(offline_http_b, group_id, msg_id)
    assert n == 1, (
        f"B 应只拉到 1 份,实际 {n} 份"
        f"(0 = B 不是群成员/当前在线/落库慢;3 = group-srv 去重没生效)")


@pytest.mark.write
@pytest.mark.xfail(strict=False, reason=(
    "group-job 老问题:发送者的其他端被推两遍(dealMsgOwner + 普通成员循环,2025-08 e0c1694 起)。"
    "与本次去重无关;group-job 修好后本用例会变 XPASS"))
def test_sender_other_end_delivered_once(logged_in_client, receiver_client, group_id):
    """发送者 A 的另一端(同账号第二条连接)每条消息只应收到 1 次。"""
    a, b = logged_in_client, receiver_client
    _wait_online(a, b, group_id)
    msg_id = uuid.uuid4().hex
    print(f"\n[dedup] msgId={msg_id}")

    _send_frames(a, group_id, msg_id, _text("owner"), 1)
    acks = _collect_acks(a, 1)
    assert acks and acks[0]["errcode"] == NON_ERR, f"发送应成功:{acks}"

    n = _count_delivers(b, [msg_id])[msg_id]
    assert n == 1, f"A 的另一端应只收到 1 次下行,实际 {n} 次"
