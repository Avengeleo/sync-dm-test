"""单聊对方在线状态 POST /user/presence(v2.34.0)。

A = DM_API_TOKEN,只查接口。B = IM_USER_ID2 / IM_TOKEN2,用 WebSocket 真的上线、断开。
B 的真机 App、PC、H5 请先退出,否则一直是在线,相关用例会跳过。

需部署:login-srv → im-gateway → user-srv → api-gateway、h5-gateway。
约 10 分钟;不跑慢用例:pytest dm_api_test/tests/test_14_direct_presence.py -m "not slow"(约 4 分钟)
接口说明:需求文档/单聊在线状态/接口说明.md
"""

import os
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from im_test.client import ImWsClient, NON_ERR

APP, PC = 0, 1
GRACE = 30      # 断开后仍算在线的秒数
STEP = 3        # 轮询间隔。每人每分钟限 60 次,不要调得太小
FIELDS = {"visible": bool, "is_online": bool, "last_online_time": int,
          "server_time": int, "next_poll_sec": int}


def _env(key):
    v = os.environ.get(key, "").strip()
    return "" if v.startswith("#") else v


def presence(client, uid):
    """查一次,返回 data。非 200 直接失败。"""
    env = client.call("/user/presence", {"user_id": int(uid)}).expect_ok()
    assert isinstance(env.data, dict), f"data 应为对象:{env.raw!r}"
    return env.data


class Peer:
    """B 的上线和断开。"""

    def __init__(self, url, uid, token):
        self.url, self.uid, self.token = url, int(uid), token
        self.conns = []

    def online(self, client_type=APP):
        c = ImWsClient(self.url, self.uid, self.token, client_type, 10,
                       app_version=_env("IM_NEW_APP_VERSION") or "9.9.9")
        c.connect()
        self.conns.append(c)
        err = c.login()
        if err != NON_ERR:
            pytest.skip(f"B 登录失败 nErr=0x{err:04x},请重抓 IM_TOKEN2")
        return c

    def close_all(self):
        for c in self.conns:
            c.close()
        self.conns = []


@pytest.fixture(scope="module")
def peer_config():
    cfg = {"url": _env("IM_WS_URL"), "uid": _env("IM_USER_ID2"), "token": _env("IM_TOKEN2")}
    if not all(cfg.values()):
        pytest.skip("缺 IM_WS_URL / IM_USER_ID2 / IM_TOKEN2,跳过需要 B 上线的用例")
    return cfg


@pytest.fixture
def peer(peer_config):
    p = Peer(**peer_config)
    yield p
    p.close_all()


@pytest.fixture
def viewer(authed_client):
    """A。接口没部署时跳过。"""
    env = authed_client.call("/user/presence", {"user_id": 1})
    if env.http_status == 404:
        pytest.skip("/user/presence 不存在,请先部署网关")
    return authed_client


@pytest.fixture
def offline_peer(viewer, peer):
    """确认 B 可见且已离线。上一条用例刚断开时要等保护期过去。"""
    d = presence(viewer, peer.uid)
    assert d["visible"], "看不到 B 的状态:检查 A、B 是否同一账号、是否互相拉黑"
    deadline = time.time() + GRACE + 20
    while d["is_online"]:
        if time.time() > deadline:
            pytest.skip("B 一直在线,请先退出 B 的真机 App、PC、H5")
        time.sleep(STEP)
        d = presence(viewer, peer.uid)
    return peer


def wait_online(viewer, uid, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = presence(viewer, uid)
        if d["is_online"]:
            return d
        time.sleep(1)
    pytest.fail(f"B 登录成功后 {timeout} 秒内没有变成在线")


def assert_stays_online(viewer, uid, seconds, beat=None, beat_every=20):
    """seconds 秒内每次查询都必须在线。beat 是需要发心跳的连接。"""
    start = last_beat = time.time()
    while time.time() - start < seconds:
        if beat and time.time() - last_beat >= beat_every:
            beat.heartbeat()
            last_beat = time.time()
        d = presence(viewer, uid)
        assert d["is_online"], f"第 {time.time() - start:.0f} 秒变成了离线:{d}"
        time.sleep(STEP)


def wait_offline(viewer, uid, timeout):
    """返回 (变成离线用了几秒, data)。"""
    start = time.time()
    while time.time() - start < timeout:
        d = presence(viewer, uid)
        if not d["is_online"]:
            return time.time() - start, d
        time.sleep(STEP)
    pytest.fail(f"{timeout} 秒后 B 仍显示在线")


# ── 接口本身 ──

def test_fields(viewer, peer_config):
    d = presence(viewer, peer_config["uid"])
    assert set(d) == set(FIELDS), f"字段不一致:{sorted(d)}"
    for k, t in FIELDS.items():
        assert type(d[k]) is t, f"{k} 类型应为 {t.__name__}:{d[k]!r}"
    assert d["next_poll_sec"] >= 5
    assert abs(d["server_time"] - time.time()) < 300, "server_time 应为秒;若只差几分钟,检查本机时间"


@pytest.mark.parametrize("body,code", [
    ({}, 1015), ({"user_id": 0}, 1015), ({"user_id": -1}, 1015), ({"user_id": "2002"}, 400),
], ids=["missing", "zero", "negative", "string"])
def test_bad_param(viewer, body, code):
    viewer.call("/user/presence", body).expect(code)


def test_need_token(viewer, peer_config):
    viewer.call("/user/presence", {"user_id": int(peer_config["uid"])}, token="").expect(401)


def test_missing_account_hidden(viewer):
    d = presence(viewer, 999999999999999999)
    assert (d["visible"], d["is_online"], d["last_online_time"]) == (False, False, 0)


def test_self_hidden(viewer, peer_config):
    """自己查自己不展示。用 B 的 token 查 B,保证 token 和 user_id 是同一人。"""
    b = viewer.fork(token=peer_config["token"])
    if b.switch_list().code != 200:
        pytest.skip("IM_TOKEN2 不能用于 dm-api")
    assert presence(b, peer_config["uid"])["visible"] is False


# ── 上线和断开 ──

def test_disconnect_shows_time_after_grace(viewer, offline_peer):
    """断开 30 秒内仍是在线,之后显示断开的时间,并且不再变化。"""
    offline_peer.online()
    d = wait_online(viewer, offline_peer.uid)
    assert d["last_online_time"] == 0, "在线时不应带最后上线时间"

    closed_at = presence(viewer, offline_peer.uid)["server_time"]
    offline_peer.close_all()
    cost, d = wait_offline(viewer, offline_peer.uid, GRACE + 15)
    assert cost >= GRACE - STEP, f"断开 {cost:.0f} 秒就显示离线,保护期应为 {GRACE} 秒"
    assert abs(d["last_online_time"] - closed_at) <= 5, f"应为断开的时间 {closed_at},实际 {d}"

    time.sleep(5)
    assert presence(viewer, offline_peer.uid)["last_online_time"] == d["last_online_time"]


def test_quick_reconnect_stays_online(viewer, offline_peer):
    """断开 10 秒后重连,全程都是在线。"""
    offline_peer.online()
    wait_online(viewer, offline_peer.uid)
    offline_peer.close_all()
    assert_stays_online(viewer, offline_peer.uid, 10)
    offline_peer.online()
    assert_stays_online(viewer, offline_peer.uid, GRACE + 5)


def test_other_end_keeps_online(viewer, offline_peer):
    """App 和 PC 都在线,App 断开后仍是在线。"""
    app = offline_peer.online(APP)
    offline_peer.online(PC)
    wait_online(viewer, offline_peer.uid)
    app.close()
    assert_stays_online(viewer, offline_peer.uid, GRACE + 5)


def test_relogin_ignores_old_connection(viewer, offline_peer):
    """同一端重新登录会踢掉旧连接,旧连接关闭不能让新连接变成离线。

    这段时间不发心跳:心跳会把状态刷新回在线,把问题盖住。
    """
    old = offline_peer.online(APP)
    offline_peer.online(APP)
    wait_online(viewer, offline_peer.uid)
    old.close()
    assert_stays_online(viewer, offline_peer.uid, GRACE + 5)


@pytest.mark.slow
def test_heartbeat_keeps_online(viewer, offline_peer):
    """只发心跳也要一直在线。

    登录 120 秒后还在线,说明网关收包时写了活跃时间;漏了这一步就会在 120 秒左右变成离线。
    """
    c = offline_peer.online()
    wait_online(viewer, offline_peer.uid)
    assert_stays_online(viewer, offline_peer.uid, 135, beat=c)


@pytest.mark.slow
def test_silent_connection_goes_offline(viewer, offline_peer):
    """连着但什么都不发,相当于突然断网:网关 60 秒后断开,再过 30 秒显示离线。"""
    offline_peer.online()
    d = wait_online(viewer, offline_peer.uid)
    cost, off = wait_offline(viewer, offline_peer.uid, 60 + GRACE + 20)
    assert cost >= 60, f"{cost:.0f} 秒就显示离线,太早"
    assert 50 <= off["last_online_time"] - d["server_time"] <= 70, f"应为网关断开的时间,实际 {off}"


# ── 拉黑和频控 ──

@pytest.mark.write
@pytest.mark.slow
def test_block_hides_both_ways(viewer, peer_config):
    """A 拉黑 B 后双方都看不到对方,取消后恢复。可见性缓存 60 秒,所以最多等 75 秒。"""
    a_uid, b_uid = _env("IM_USER_ID"), peer_config["uid"]
    b = viewer.fork(token=peer_config["token"])
    if not a_uid or b.switch_list().code != 200:
        pytest.skip("需要 IM_USER_ID,且 IM_TOKEN2 能用于 dm-api")
    info = viewer.call("/user/info/friend", {"friend_user_id": str(b_uid)})
    if not info.is_ok() or str((info.data or {}).get("status")) != "1":
        pytest.skip(f"A、B 需要是好友且没有拉黑:{info!r}")

    def wait_visible(want):
        deadline = time.time() + 75
        while time.time() < deadline:
            got = (presence(viewer, b_uid)["visible"], presence(b, a_uid)["visible"])
            if got == (want, want):
                return
            time.sleep(STEP)
        pytest.fail(f"75 秒后 (A看B, B看A) = {got},应都为 {want}。"
                    "也请确认 DM_API_TOKEN 是 IM_USER_ID 这个账号的")

    def set_black(status):
        viewer.call("/user/black/set", {"friend_user_id": str(b_uid), "status": status}).expect_ok()

    wait_visible(True)
    try:
        set_black("2")
        wait_visible(False)
    finally:
        set_black("1")
    wait_visible(True)


@pytest.mark.slow
def test_rate_limit(viewer, peer_config):
    """每人每分钟 60 次。超出返回 503,不能返回「离线」。放最后,跑完要等下一分钟才恢复。"""
    def hit(_):
        return viewer.fork().call("/user/presence", {"user_id": int(peer_config["uid"])})

    # 跨分钟时计数会清零,130 次能保证其中一分钟超过 60
    with ThreadPoolExecutor(8) as pool:
        envs = list(pool.map(hit, range(130)))
    codes = {e.code for e in envs}
    assert codes == {200, 503}, f"应只有 200 和 503,实际 {codes}"
    assert all(not e.data for e in envs if e.code == 503), "被限频时不应带状态数据"

    time.sleep(61 - time.time() % 60)
    presence(viewer, peer_config["uid"])
