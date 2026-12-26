"""安全报告 r3 最后补的几处（dm-im c91c9d5）：超级群撤回和编辑、普通群编辑推送、通话 token、已读同步。

每项只操作本轮新发的消息和本轮脚本自己的连接；每个请求只发一次，超时即停。
账号约定：A、B 互为好友；普通群里 A 是群主，频道 IM_SECURITY_R3_CHANNEL_ID 里 A 是群主或管理员；B 都是普通成员，两人都能发言。
"""
import uuid

import requests

from im_test import proto_min as p
from im_test import security_group_p2 as group
from im_test import security_r3 as r3
from im_test.security_device import NON_ERR
from im_test.security_p2_config import P2Blocked, P2Error, require
from im_test.security_wire import fields, one, text

RADIO_ADMIN_CANCEL, RADIO_EDIT, GROUP_EDIT = 0x3005, 0x3208, 0x2310  # ACK 都是命令号加 1
# 撤回和编辑生效后，在线成员收到的命令。
PUSH = {r3.RADIO_CANCEL: 0x300C, RADIO_ADMIN_CANCEL: 0x3008, RADIO_EDIT: RADIO_EDIT}
SYNC = {"read_sync_channel": (0x3205, 0x3207), "read_sync_call": (0x4121, 0x4123)}
ERR_RADIO_ADMIN, ERR_CHAT_PARAMETER = 0x8504, 0x8203
P2P, GROUP = 1, 2
ORIGINAL = b"im-security-r3"

CHANNEL_CASES = tuple("channel_%s_%s" % (who, action)
                      for action in ("cancel", "edit") for who in ("own", "admin", "forged"))
GROUP_CASES = ("group_edit_own", "group_edit_other")
CALL_CASES = ("call_token_agora", "call_token_livekit")
# 只有走 HTTP 接口鉴权的场景才需要 v1、v2 各跑一遍。
CASES = tuple((case, "v1") for case in CHANNEL_CASES + GROUP_CASES + tuple(SYNC)) + tuple(
    (case, version) for case in CALL_CASES for version in ("v1", "v2"))


class CallTokenClient:
    """取通话 token；token 只判断有没有，不保存、不输出。"""

    def __init__(self, config, suffix, version, post=None):
        self._user, self._token = config["user_id" + suffix], config["token" + suffix]
        self._base, self._timeout = config["http_base"] + "/signal/" + version, config["timeout"]
        self._post = post or requests.post

    def __repr__(self):
        return "CallTokenClient(<凭证已隐藏>)"

    def request(self, kind, channel, call_type, peer=0, group_id=0):
        """返回业务码，拿到 token 才是 NON_ERR。livekit 失败时没有业务码，记成 0。"""
        first = 5 if kind == "agora" else 3
        body = p._fs(1, channel) + p._fv(first, call_type) + p._fv(first + 1, peer) + p._fv(first + 2, group_id)
        try:
            r = self._post("%s/%s_token" % (self._base, kind), data=body, timeout=self._timeout, allow_redirects=False,
                           headers={"Authorization": f"{self._token}:{self._user}", "Content-Type": "application/octet-stream"})
            status, raw = r.status_code, r.content
            kind_of = r.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        except Exception:
            raise P2Error("通话 token 请求失败，结果未知") from None
        if kind == "livekit" and ((status == 400 and not raw) or (status == 200 and kind_of == "application/json")):
            return 0  # 旧接口的拒绝形态：HTTP 400 空包体，或者提示升级的 JSON
        require(status == 200 and kind_of in ("application/x-protobuf", "application/protobuf"),
                "通话 token 接口 HTTP=%d，没有返回 protobuf" % status)
        if kind == "livekit":
            require(bool(text(fields(raw, {1: 2, 2: 2}), 2)), "livekit 返回成功但没有 token")
            return NON_ERR
        parsed = fields(raw, {1: 2, 2: 2, 3: 2, 4: 2, 5: 0, 6: 2, 7: 2, 8: 0, 9: 0, 10: 0, 11: 2})
        code = one(parsed, 10, 0)
        require(bool(text(parsed, 2)) == (code == NON_ERR), "通话 token 的业务码和有没有 token 对不上")
        return code


class Live(r3.Live):
    def calls(self, suffix, version):
        return CallTokenClient(self.config, suffix, version)


def require_ready(config, case):
    r3.require_ready(config, "chat_cancel")  # 只检查环境、版本、写许可和 A/B 账号
    if case in GROUP_CASES + CALL_CASES:
        if not config["p2_group"]:
            raise P2Blocked("缺少普通群配置")
    elif case != "read_sync_call" and not config["r3_channel"]:
        raise P2Blocked("缺少 IM_SECURITY_R3_CHANNEL_ID：A 是群主或管理员、B 是普通成员的超级群")
    if case in GROUP_CASES:
        require(config["p2_owner"] == config["user_id"], "普通群的群主必须是 A，B 是普通成员")


def _online(live, expected):
    """等登录状态生效再操作，否则推送会被当成离线跳过。"""
    for suffix, kinds in expected.items():
        client = live.devices(suffix)
        r3._wait(live, lambda: kinds <= {d.client_type for d in
                                         client.device_list(version="v1").require_success(client.user_id).devices},
                 "登录后设备列表里没有本次连接")


def _until(live, read, ready, message):
    """等到记录存在并且满足条件。"""
    def check():
        row = read()
        return row is not None and ready(row)
    r3._wait(live, check, message)


def _pushed(session, command, marker, timeout=None):
    return session.wait(command, timeout=timeout, predicate=lambda event: marker in event.body)


def _modify(session, command, body, actor, channel_id, msg_id):
    """发一次超级群撤回或编辑，返回业务码；ACK 必须对应本人、本频道、本消息。"""
    session.send(command, body)
    event = _pushed(session, command + 1, msg_id.encode())
    require(event is not None, "未收到超级群撤回或编辑的 ACK；不重发")
    parsed = fields(event.body, {1: 0, 2: 0, 3: 2, 4: 0, 5: 0, 6: 2, 7: 0, 8: 0, 9: 0})
    require(one(parsed, 1) == actor and one(parsed, 2) == channel_id and text(parsed, 3) == msg_id,
            "超级群撤回或编辑 ACK 的账号、频道或消息 ID 不匹配")
    return one(parsed, 5, 0)


def _channel(live, case, record):
    """own=B 动自己的，admin=A 动 B 的，forged=B 自称 A 去动 A 的。前两种刚发出就操作，不等入库。"""
    config, channel_id = live.config, live.config["r3_channel"]
    who, action = case.split("_")[1:]
    sender, actor = {"own": ("2", "2"), "admin": ("2", ""), "forged": ("", "2")}[who]
    sender_id, actor_id, a = config["user_id" + sender], config["user_id" + actor], config["user_id"]
    claimed = a if who == "forged" else actor_id
    edited = b"im-security-r3-edited-" + uuid.uuid4().hex.encode()
    store = live.channel("")

    def read(msg_id):
        rows = store.by_id(channel_id, [msg_id], "v1").require_success().messages
        return (rows[0].from_id, rows[0].operation, rows[0].is_edit, rows[0].content) if rows else None

    with live.session("") as session_a, live.session("2") as session_b:
        sessions = {"": session_a, "2": session_b}
        _online(live, {"": {2}, "2": {2}})

        def send():
            msg_id = r3._new_id(record)
            body = p._fv(2, channel_id) + p._fs(3, msg_id) + p._fb(6, ORIGINAL)
            r3._radio(sessions[sender], r3.RADIO_CHAT, body, r3.RADIO_CHAT_ACK, sender_id, channel_id, msg_id)
            return msg_id

        def modify(command):
            if command == RADIO_EDIT:
                # 内层发送者一律填 A，服务端要改回原消息的发送者。
                inner = p._fv(1, a) + p._fv(2, channel_id) + p._fs(3, target) + p._fb(6, edited)
                body = p._fv(1, claimed) + p._fv(2, channel_id) + p._fs(3, target) + p._fb(4, inner)
            else:
                body = p._fv(1, claimed) + p._fv(2, channel_id) + p._fs(3, target)
            return _modify(sessions[actor], command, body, actor_id, channel_id, target)

        target = send()
        if who == "forged":
            commands = (RADIO_EDIT,) if action == "edit" else (r3.RADIO_CANCEL, RADIO_ADMIN_CANCEL)
            # 刚发出时服务端可能还查不到原消息，会先受理再由 channel-job 丢弃，所以这一次两种码都可以。
            require(modify(commands[0]) in (NON_ERR, ERR_RADIO_ADMIN), "越权操作返回了预期外的业务码")
            control = send()
            r3._wait(live, lambda: read(control), "对照消息没有入库，超级群消息链路异常")
            for command in commands:
                require(modify(command) == ERR_RADIO_ADMIN, "普通成员操作别人的消息，没有返回无权限")
            r3._hold(live, lambda: read(target), (sender_id, 0, 0, ORIGINAL), "消息被普通成员撤回或编辑了")
            for command in commands:
                require(_pushed(session_a, PUSH[command], target.encode(), 1) is None, "越权操作推送给了在线成员")
            return
        command = RADIO_EDIT if action == "edit" else r3.RADIO_CANCEL if who == "own" else RADIO_ADMIN_CANCEL
        code = modify(command)
        require(code == NON_ERR, "有权限的撤回或编辑被拒绝，业务码 0x%04x" % code)
        # 撤回类型：1=管理员撤回，2=本人撤回；编辑不改变发送者。
        expected = {"edit": (sender_id, 0, 1, edited),
                    "cancel": (sender_id, 2 if who == "own" else 1, 0, ORIGINAL)}[action]
        _until(live, lambda: read(target), lambda row: row == expected, "撤回或编辑返回成功，但没有生效")
        push = _pushed(sessions["2" if actor == "" else ""], PUSH[command], target.encode())
        require(push is not None, "对方在线，但没有收到撤回或编辑的推送")
        if action == "edit":
            chat = p.decode(push.body)
            require(chat.get(1) == sender_id and chat.get(2) == channel_id and chat.get(6) == edited,
                    "编辑推送里的发送者不是原消息的发送者")


def _group_edit(live, case, version, record):
    """B 编辑群消息，看 A 在线收到什么、离线记录变成什么。

    own：外层填 B 自己的消息，内层冒充 A、指向 A 的消息。other：直接编辑 A 的消息，再编辑自己的作对照；
    同群消息按序处理，对照已经推到说明前一条也处理完了。
    """
    config, group_id, a, b = live.config, live.config["p2_group"], live.config["user_id"], live.config["user_id2"]
    with live.session("") as session_a, live.session("2") as session_b:
        _online(live, {"": {2}, "2": {2}})

        def send(session, sender):
            msg_id = r3._new_id(record)
            group.group_ack(session.request(group.CHAT, group.chat_body(sender, group_id, msg_id), group.CHAT_ACK),
                            sender, group_id, msg_id, NON_ERR)
            return msg_id

        def edit(msg_id, inner_id, codes):
            content = b"im-security-r3-edited-" + uuid.uuid4().hex.encode()
            inner = p._fv(1, group_id) + p._fv(2, a) + p._fs(5, inner_id) + p._fb(8, content) + p._fv(10, 5)
            body = p._fv(1, a) + p._fv(2, group_id) + p._fs(3, msg_id) + p._fb(4, inner)
            group.group_ack(session_b.request(GROUP_EDIT, body, GROUP_EDIT + 1), b, group_id, msg_id, codes)
            return content

        def row(suffix, msg_id):
            return next((r for r in live.queue(suffix, version).queue()
                         if r.command == group.DELIVER and r.msg_id == msg_id), None)

        victim = send(session_a, a)
        before = r3._wait(live, lambda: row("2", victim), "A 的消息没有出现在 B 的离线记录里，群消息链路异常")
        forged = edit(victim, victim, (NON_ERR, group.FORBIDDEN)) if case == "group_edit_other" else None
        mine = send(session_b, b)
        content = edit(mine, victim, NON_ERR)
        push = _pushed(session_a, GROUP_EDIT, content)
        require(push is not None, "B 编辑自己的消息，在线的 A 没有收到推送")
        if forged:
            require(_pushed(session_a, GROUP_EDIT, forged, 1) is None, "越权编辑推送给了在线成员")
            r3._hold(live, lambda: row("2", victim), before, "A 的消息被他人编辑了")
            return

        def inner_of(raw):
            chat = p.decode(raw)
            return chat.get(1), chat.get(2), chat.get(5), chat.get(8)

        expected = (group_id, b, mine.encode(), content)
        require(inner_of(push.body) == expected, "群编辑推送采用了内层填写的发送者或消息 ID")
        _until(live, lambda: row("", mine), lambda r: content in r.raw, "编辑返回成功，但离线记录没有更新")
        require(inner_of(p.decode(row("", mine).raw)[2]) == expected, "群编辑的离线记录采用了内层填写的发送者或消息 ID")


def _call_token(live, case, version):
    """群通话的频道名就是群 ID，单聊不能拿它取 token；正常单聊和群通话不受影响。"""
    config, kind = live.config, case.rsplit("_", 1)[1]
    client, group_id, peer = live.calls("", version), config["p2_group"], config["user_id2"]
    number = str(9 * 10 ** 17 + uuid.uuid4().int % 10 ** 17)  # 纯数字，但不是群 ID
    for channel in (uuid.uuid4().hex, number):
        code = client.request(kind, channel, P2P, peer=peer)
        require(code == NON_ERR, "好友之间正常的单聊通话拿不到 token，业务码 0x%04x" % code)
    code = client.request(kind, str(group_id), GROUP, group_id=group_id)
    require(code == NON_ERR, "群成员拿不到群通话 token，业务码 0x%04x" % code)
    code = client.request(kind, str(group_id), P2P, peer=peer)
    require(code != NON_ERR, "单聊用群 ID 当频道名，仍然拿到了 token")
    require(code == (ERR_CHAT_PARAMETER if kind == "agora" else 0), "单聊用群 ID 被拒，但业务码 0x%04x 不对" % code)


def _read_sync(live, case):
    """A 的 PC 端发已读同步，包里填 B：只能通知 A 自己的网页端，不能通知到 B。

    标记是随机的，不对应真实消息，不会改动任何人的已读状态。
    """
    command, deliver = SYNC[case]
    a, b, marker = live.config["user_id"], live.config["user_id2"], uuid.uuid4().hex[:24]
    if case == "read_sync_channel":
        body = p._fv(1, b) + p._fv(2, live.config["r3_channel"]) + p._fs(3, marker)
    else:
        body = p._fv(1, b) + p._fs(2, marker) + p._fv(3, b)
    with live.session("") as web, live.session("2") as other, live.session("", 1) as pc:
        _online(live, {"": {1, 2}, "2": {2}})
        ack = pc.request(command, body, command + 1)
        require(one(fields(ack.body, {1: 0}), 1) == NON_ERR, "已读同步未明确成功")
        own = _pushed(web, deliver, marker.encode())
        require(_pushed(other, deliver, marker.encode(), 2) is None, "已读同步通知发给了包内填写的账号")
        require(own is not None, "A 的网页端没有收到自己 PC 端的已读同步")
        require(p.decode(own.body).get(1) == a, "已读同步通知里的账号不是登录者本人")


def run_case(config, case, version, *, live=None, record=lambda *_: None):
    require((case, version) in CASES, "未知场景")
    require_ready(config, case)
    live = live or Live(config)
    live.idle()
    if case in CHANNEL_CASES:
        _channel(live, case, record)
    elif case in GROUP_CASES:
        _group_edit(live, case, version, record)
    elif case in CALL_CASES:
        _call_token(live, case, version)
    else:
        _read_sync(live, case)
