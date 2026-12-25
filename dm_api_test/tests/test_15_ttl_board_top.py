"""限时消息:置顶到期后不再返回;保持消息后置顶也跟着保持。

需部署:group-srv、radio-srv、api-gateway,以及 board_msg_top 加字段的 SQL;
最后一条还要 dm-im 的 group-job、channel-job。
前提:DM_API_TOKEN 是 IM_TTL_GROUP_ID、IM_TTL_CHANNEL_ID 的群主。
DM_API_PREFIX 要用 App 的(/api/v2),H5 网关没有置顶接口。
"""

import os
import time
import uuid

import pytest

from im_test.client import ImWsClient, NON_ERR
from im_test.ttl_conv import DAY

pytestmark = pytest.mark.write

SOON = 6  # 置顶几秒后到期
GROUP_TYPE = {"radio": 1, "group": 2}


def _env(key):
    v = os.environ.get(key, "").strip()
    return "" if v.startswith("#") else v


class Pin:
    def __init__(self, client, kind, conv_id):
        self.client, self.kind, self.conv_id = client, kind, conv_id
        self.args = {"group_id": conv_id, "group_type": GROUP_TYPE[kind]}

    def set(self, expire_at, msg_id=""):
        text = f"[selftest] pin-{uuid.uuid4().hex[:6]}"
        self.client.call("/board/board_msg_top", {
            **self.args, "msg_content": text, "msg_id": msg_id, "expire_at": expire_at}).expect_ok()
        return text

    def get(self):
        """当前置顶内容,没有返回 None。"""
        env = self.client.call("/board/get_board_msg_top", {
            "group_ids": self.conv_id, "group_type": GROUP_TYPE[self.kind]}).expect_ok()
        return ((env.data or {}).get(self.conv_id) or {}).get("msg_content")

    def cancel(self):
        self.client.call("/board/board_msg_top_cancel", self.args)


@pytest.fixture(params=["group", "radio"])
def pin(request, authed_client):
    name = {"group": "IM_TTL_GROUP_ID", "radio": "IM_TTL_CHANNEL_ID"}[request.param]
    if not _env(name):
        pytest.skip(f"未配置 {name},跳过")
    if authed_client.call("/board/get_board_msg_top", {}).http_status == 404:
        pytest.skip("没有置顶接口:DM_API_PREFIX 要用 /api/v2")
    p = Pin(authed_client, request.param, _env(name))
    current = p.get()
    if current and not current.startswith("[selftest]"):
        pytest.skip("这个会话已有别人的置顶,换一个测试专用会话")
    yield p
    p.cancel()


def _soon_ms():
    return int((time.time() + SOON) * 1000)


def test_pin_expires(pin):
    text = pin.set(_soon_ms())
    assert pin.get() == text, "刚置顶就查不到。若本机时间比服务器慢几秒以上,先校准"
    time.sleep(SOON + 3)
    assert pin.get() is None, "到期后仍返回置顶"


def test_pin_without_expire_stays(pin):
    text = pin.set(0)
    time.sleep(SOON + 3)
    assert pin.get() == text


def test_new_pin_replaces_expire(pin):
    """先置顶会到期的,再换成不到期的,旧的到期时间不能留下来。"""
    pin.set(_soon_ms())
    text = pin.set(0)
    time.sleep(SOON + 3)
    assert pin.get() == text


def test_keep_message_keeps_pin(pin):
    """保持原消息后,置顶改为不到期。置顶故意设成几秒后到期,没同步就会消失。"""
    cfg = [_env(k) for k in ("IM_WS_URL", "IM_USER_ID", "IM_TOKEN")]
    if not all(cfg):
        pytest.skip("缺 IM_WS_URL / IM_USER_ID / IM_TOKEN")
    owner = ImWsClient(cfg[0], cfg[1], cfg[2], 2, 10)
    owner.connect()
    try:
        if owner.login() != NON_ERR:
            pytest.skip("A 登录失败,请重抓 IM_TOKEN")
        conv_id = int(pin.conv_id)
        ack = owner.ttl_set(pin.kind, conv_id, DAY)
        assert ack["errcode"] == NON_ERR, f"设时长失败 0x{ack['errcode']:04x},IM_USER_ID 要是群主"
        r = owner.send_ttl_chat(pin.kind, conv_id, "[selftest] ttl-pin")
        assert r["errcode"] == NON_ERR and r["expire_at"] > 0
        time.sleep(3)  # 等落库

        text = pin.set(int((time.time() + 15) * 1000), msg_id=r["msg_id"])
        ack = owner.msg_keep(pin.kind, conv_id, r["msg_id"], 1)
        assert ack["errcode"] == NON_ERR, f"保持失败 0x{ack['errcode']:04x}"
        time.sleep(18)
        assert pin.get() == text, "消息已保持,置顶却到期了:没有同步到 board_msg_top"
    finally:
        owner.ttl_set(pin.kind, int(pin.conv_id), 0)
        owner.close()
