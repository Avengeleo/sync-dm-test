"""限时消息:旧版本 App 收不到限时提示和保持事件(不认识这些命令),普通消息照常。

低版本取 IM_OLD_APP_VERSION。每条都用一条普通消息垫底:普通消息收到了、提示没收到,
才说明是版本门挡住的,而不是还没送到。前提同 test_30,且 IM_CLIENT_TYPE_B=0(App)。
"""

import time

import pytest

from im_test import proto_min
from im_test.client import NON_ERR
from im_test.offline_drain import drain_single
from im_test.ttl_conv import DAY

pytestmark = pytest.mark.write


@pytest.fixture(autouse=True)
def _needs_app(im_config):
    if im_config["client_type_b"] != 0:
        pytest.skip("版本门只管 App,需要 IM_CLIENT_TYPE_B=0")


def _set_and_keep(conv):
    """产生一条限时提示和一条保持事件,并确认 A 的 Web 端都收到了。"""
    conv.set_ttl_ok(DAY)
    assert conv.wait_ttl_notice(conv.a, DAY), "Web 端应收到限时提示"
    msg_id = conv.send_stored("old-ver")["msg_id"]
    assert conv.keep(msg_id, 1)["errcode"] == NON_ERR
    assert conv.wait_keep_notice(conv.a, msg_id, kept=1), "Web 端应收到保持事件"


def _marker_to_a(conv):
    """发一条 A 收得到的普通消息,返回 msgId。社群里由 A 自己发(B 可能没有发言权限)。"""
    client, conv_id = (conv.a, conv.id_for_a) if conv.kind == "radio" else (conv.b, conv.id_for_b)
    r = client.send_ttl_chat(conv.kind, conv_id, f"[selftest] marker-{int(time.time())}")
    assert r["errcode"] == NON_ERR, f"普通消息发送失败 errcode=0x{r['errcode']:04x}"
    return r["msg_id"]


@pytest.mark.parametrize("ttl_conv", ["single", "group"], indirect=True)
def test_old_app_online(ttl_conv, old_receiver_client):
    app = old_receiver_client  # A 的 App 端,低版本
    _set_and_keep(ttl_conv)
    marker = _marker_to_a(ttl_conv)
    f_id = {"single": 3, "group": 5}[ttl_conv.kind]
    assert app.recv_match(ttl_conv.cmd["deliver"],
                          lambda b: proto_min.decode(b).get(f_id, b"").decode(),
                          lambda m: m == marker), "低版本 App 应能收到普通消息"
    blocked = {ttl_conv.cmd["notice"], ttl_conv.cmd["keep_notice"]}
    assert not app.stashed_cmds() & blocked, "低版本 App 收到了限时提示或保持事件"


def _pull(http, conv, client_type):
    """返回 A 在该端拉到的 (msgId 集合, 提示类型集合)。提示类型统一成 notice / keep_notice。"""
    if conv.kind == "radio":
        code, rows = http.channel_events(conv.id_for_a, client_type=client_type)
        names = {3: "notice", 4: "keep_notice"}
        got = {names[r["event_type"]] for r in rows if r["event_type"] in names}
    else:
        if conv.kind == "single":
            code, rows = http.offline_chat(client_type=client_type, limit=100)
        else:
            code, rows = http.group_pull(conv.id_for_a, client_type=str(client_type))
        cmds = {r["cmd_id"] for r in rows}
        got = {n for n in ("notice", "keep_notice") if conv.cmd[n] in cmds}
    assert code == 200, f"离线拉取失败 HTTP {code}"
    return {r["msg_id"] for r in rows}, got


def test_old_app_offline(ttl_conv, old_version_offline_http):
    http = old_version_offline_http  # A 的 App 端,低版本,已离线
    if ttl_conv.kind == "single":
        drain_single(http, client_type=0)
        drain_single(http, client_type=2)
    _set_and_keep(ttl_conv)
    marker = _marker_to_a(ttl_conv)

    deadline = time.time() + 45
    while True:
        ids, got = _pull(http, ttl_conv, client_type=0)
        if marker in ids:
            break
        assert time.time() < deadline, "低版本 App 45 秒内拉不到普通消息"
        time.sleep(1)
    assert got == set(), f"低版本 App 拉到了 {got}"

    _, web = _pull(http, ttl_conv, client_type=2)
    assert web == {"notice", "keep_notice"}, f"Web 端应两种都能拉到,实际 {web}"
