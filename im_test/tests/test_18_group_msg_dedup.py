"""群消息按 msgId 去重自测(配套 sync-dm-im fix/group-msg-dedup,dev 走 develop f5a4b23)。

背景(2026-12-10 生产):iOS 重连后 1 毫秒内把同一 msgId 的 0x2001 发了 3 帧,
group-srv 每帧都写 Kafka,group-job 处理 3 遍,离线成员收到 3 次推送、离线表存了 3 份。
修复:group-srv onGroupMsg 用 Redis SETNX(群+发送者+msgId,10 分钟)去重,
重复帧不再投递,直接回首次 sendtime 的成功 ACK;投递失败会删标记,允许重发。

用例(都会往 IM_GROUP_ID 真实群发 [selftest] 文本,别用生产大群):
  1. 同一 msgId 连发 3 帧 → 3 个 ACK 都成功且 sendtime 相同;另一端只收到 1 次下行
  2. 先正常发一条,过几秒用同一 msgId 重发 → ACK 成功、sendtime 不变;另一端不再收到
  3. 回归:连发 3 条不同 msgId → 3 条都正常投递(去重不能误伤)
  4. 离线:同一 msgId 连发 3 帧 → 离线成员 B 只拉到 1 份(修复前是 3 份)

部署前跑:1、2、4 应失败(B 收到/拉到 3 份),3 通过——可用来确认用例本身有效。
部署 dm-im group-srv 后跑:4 条全过。

需要的 .env:
  IM_WS_URL / IM_USER_ID / IM_TOKEN       发送端 A(clientType=IM_CLIENT_TYPE,默认 2=Web)
  IM_CLIENT_TYPE_B                        A 账号第二条连接的端类型,须 ≠ IM_CLIENT_TYPE(默认 0=App)
  IM_GROUP_ID                             A 所在的测试群
  IM_HTTP_BASE_URL + IM_USER_ID2/IM_TOKEN2  用例 4:第二账号 B(同群成员,跑时不要在线)

运行:pytest im_test/tests/test_18_group_msg_dedup.py -v -s

iOS 推送合并(ipush apns_collapse_id)无法用 WS/HTTP 断言:跑完用例 4 后看 dev 的 ipush 日志,
搜用例打印的 msgId,`request Info` 里应带 "apns_collapse_id":"<msgId>"(需 B 有 iOS 推送 token)。
"""

import time
import uuid

import pytest

from im_test import proto_min
from im_test.client import NON_ERR, GROUP_CHAT, GROUP_CHAT_ACK, GROUP_DELIVER

BURST = 3              # 生产现场是 3 帧
ACK_TIMEOUT = 10       # 收齐 ACK 的总等待
DELIVER_WINDOW = 8     # 观察另一端下行的窗口:正常 1~2 秒到,重复下行也在这之内
OFFLINE_WAIT = 8       # 离线用例:发完先等 group-job 处理完再拉
OFFLINE_SETTLE = 6     # 首次拉到后再继续拉一会儿,把晚到的重复行也算上
OFFLINE_TIMEOUT = 45


@pytest.fixture
def group_id(im_config):
    gid = im_config.get("group_id")
    if not gid:
        pytest.skip("未配置 IM_GROUP_ID,跳过群消息去重用例")
    return int(gid)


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
        assert code == 200, f"群离线拉取 HTTP {code}(鉴权/域名?)"
        n = sum(1 for r in rows if r["msg_id"] == msg_id)
        if n and total == 0:
            deadline = min(deadline, time.time() + OFFLINE_SETTLE)
        total += n
        time.sleep(1)
    return total


@pytest.mark.write
def test_dup_frames_delivered_once(logged_in_client, receiver_client, group_id):
    """同一 msgId 连发 3 帧:3 个 ACK 都成功且 sendtime 相同,另一端只收到 1 次下行。"""
    a, b = logged_in_client, receiver_client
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
        f"另一端应只收到 1 次下行,实际 {counts[msg_id]} 次"
        f"(3 次 = group-srv 去重没生效,确认 dev 已发 develop 版 group-srv)")


@pytest.mark.write
def test_resend_same_msgid_not_redelivered(logged_in_client, receiver_client, group_id):
    """正常发一条,几秒后用同一 msgId 重发(模拟 ACK 丢了客户端重发):ACK 成功、sendtime 不变,不再投递。"""
    a, b = logged_in_client, receiver_client
    msg_id = uuid.uuid4().hex
    content = _text("resend")
    print(f"\n[dedup] msgId={msg_id}")

    _send_frames(a, group_id, msg_id, content, 1)
    first = _collect_acks(a, 1)
    assert first and first[0]["errcode"] == NON_ERR, f"首次发送应成功,实际 {first}"
    assert _count_delivers(b, [msg_id])[msg_id] == 1, "首次发送另一端应收到 1 次下行"

    _send_frames(a, group_id, msg_id, content, 1)
    again = _collect_acks(a, 1)
    assert again and again[0]["errcode"] == NON_ERR, f"重发应回成功 ACK,实际 {again}"
    assert again[0]["sendtime"] == first[0]["sendtime"], (
        f"重发的 ACK 应沿用首次 sendtime {first[0]['sendtime']},实际 {again[0]['sendtime']}")
    assert _count_delivers(b, [msg_id])[msg_id] == 0, "重发不应再次投递"


@pytest.mark.write
def test_distinct_msgids_all_delivered(logged_in_client, receiver_client, group_id):
    """回归:连发 3 条不同 msgId,都要正常投递,去重不能误伤。"""
    a, b = logged_in_client, receiver_client
    msg_ids = [uuid.uuid4().hex for _ in range(BURST)]
    for mid in msg_ids:
        _send_frames(a, group_id, mid, _text("distinct"), 1)

    acks = _collect_acks(a, BURST)
    assert len(acks) == BURST, f"应收到 {BURST} 个 ACK,实际 {len(acks)}:{acks}"
    assert all(ack["errcode"] == NON_ERR for ack in acks), f"ACK 应全部成功:{acks}"
    assert {ack["msg_id"] for ack in acks} == set(msg_ids), "每条消息各有一个 ACK"

    counts = _count_delivers(b, msg_ids)
    assert all(c == 1 for c in counts.values()), f"每条消息另一端都应收到 1 次:{counts}"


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
