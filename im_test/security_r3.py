"""安全报告 r3 的补充自测（dm-im 部分），只补旧套件没有的场景。

每项只操作本轮新发的消息和本轮脚本自己的连接；每个请求只发一次，超时即停。
账号约定：A 是普通群群主，B 是普通成员；频道 P 里 A 是成员、B 不是。
"""
import re
import time
import uuid

from im_test import proto_min as p
from im_test import security_group_p2 as group
from im_test import security_message_mutation as chat
from im_test.security_channel import ChannelRequestError
from im_test.security_channel_identity import SecurityChannelIdentityClient
from im_test.security_channel_mentions import MentionSendError, _radio_ack
from im_test.security_device import DeviceRequestError, NON_ERR, SecurityDeviceClient
from im_test.security_p2_config import P2Blocked, P2Error, idle_accounts, require
from im_test.security_wire import SecurityWireError, WireSession, fields, one, text

HEARTBEAT, HEARTBEAT_ACK = 0x0001, 0x0002
ROBOT, ROBOT_ACK = 0x1227, 0x1228
RADIO_CHAT, RADIO_CHAT_ACK = 0x3001, 0x3002
RADIO_CANCEL, RADIO_CANCEL_ACK = 0x3009, 0x300A

GROUP_CASES = ("group_own_cancel", "group_owner_cancel", "group_forged_cancel")
CHAT_CASES = ("chat_cancel", "chat_edit", "chat_unknown_cancel")
DEVICE_CASES = ("device_list", "kick_other_uid", "kick_missing_uid")
# 只有走 HTTP 接口鉴权的场景才需要 v1、v2 各跑一遍。
CASES = tuple((case, "v1") for case in GROUP_CASES + CHAT_CASES + ("robot_identity",)) + tuple(
    (case, version) for case in DEVICE_CASES + ("channel_nonmember",) for version in ("v1", "v2"))

# 诊断文案固定、不含凭证的异常，可以直接写进报告。
FAILURES = (P2Error, SecurityWireError, DeviceRequestError, ChannelRequestError,
            MentionSendError, chat.MessageMutationError)


class Live:
    """真实连接的入口；单测用内存实现替换。"""
    clock = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)

    def __init__(self, config):
        self.config = config

    def idle(self):
        idle_accounts(self.config, "85")

    def session(self, suffix, client_type=2):
        c = self.config
        return WireSession(c["ws_url"], c["user_id" + suffix], c["token" + suffix], client_type=client_type,
                           timeout=c["timeout"], app_version=c["app_version"])

    def queue(self, suffix, version):
        return group.GroupStore({**self.config, "p2_version": version}, suffix)

    def chats(self, suffix):
        c = self.config
        return chat.MutationHttpClient(c["http_base"], c["token" + suffix], c["user_id" + suffix], c["timeout"])

    def devices(self, suffix):
        c = self.config
        return SecurityDeviceClient(c["http_base"], c["token" + suffix], c["user_id" + suffix], timeout=c["timeout"])

    def channel(self, suffix):
        c = self.config
        return SecurityChannelIdentityClient(c["http_base"], c["token" + suffix], c["user_id" + suffix],
                                             timeout=c["timeout"], client_type=2)


def require_ready(config, case):
    if config["target_env"] != "dev":
        raise P2Blocked("只在 dev 运行，请设置 IM_SECURITY_ENV=dev")
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", config["deployment"])
            or config["deployment"].lower() in ("unspecified", "latest", "placeholder")):
        raise P2Blocked("缺少实际部署版本")
    if not config["p2_allow_write"] or not config["p2_confirmed"]:
        raise P2Blocked("未同时给出写许可和专用账号确认")
    required = ["http_base", "ws_url", "user_id", "token", "user_id2", "token2"]
    required += ["p2_group", "p2_owner"] if case in GROUP_CASES else ["channel_id"] if case == "channel_nonmember" else []
    if any(not config[key] for key in required):
        raise P2Blocked("缺少 A/B 账号、地址、普通群或频道 P 配置")
    require(config["user_id"] != config["user_id2"] and config["token"] != config["token2"], "A/B 必须是不同账号")
    if case in GROUP_CASES:
        require(config["p2_owner"] == config["user_id"], "普通群的群主必须是 A，B 是普通成员")


def _wait(live, read, message):
    """轮询到读出结果为止；到期判失败，而不是记成跳过。"""
    end = live.clock() + live.config["timeout"]
    while True:
        value = read()
        if value:
            return value
        require(live.clock() < end, message)
        live.sleep(.25)


def _hold(live, read, expected, message, seconds=2):
    end = live.clock() + seconds
    while True:
        require(read() == expected, message)
        if live.clock() >= end:
            return
        live.sleep(.25)


def _new_id(record):
    msg_id = uuid.uuid4().hex
    record("new_message_id", msg_id)  # 发送前先留下 ID，结果未知时按它核对，不重发
    return msg_id


def _group(live, case, version, record):
    """发出后立刻撤回，不等入库。

    再发一条不撤回的消息作对照：同群消息按序处理，对照可见说明前一条也处理完了，
    避免把“消息根本没入库”当成撤回成功。
    """
    config, group_id = live.config, live.config["p2_group"]
    sender, actor = {"group_own_cancel": ("2", "2"), "group_owner_cancel": ("2", ""),
                     "group_forged_cancel": ("", "2")}[case]
    sender_id, actor_id = config["user_id" + sender], config["user_id" + actor]
    store = live.queue("" if sender else "2", version)

    def visible(msg_id):
        return any(row.command == group.DELIVER and row.msg_id == msg_id for row in store.queue())

    with live.session("") as a, live.session("2") as b:
        sessions = {"": a, "2": b}

        def send():
            msg_id = _new_id(record)
            event = sessions[sender].request(group.CHAT, group.chat_body(sender_id, group_id, msg_id), group.CHAT_ACK)
            group.group_ack(event, sender_id, group_id, msg_id, NON_ERR)
            return msg_id

        target = send()
        # 伪造项里 B 在包内自称 A；另两项填的都是真实发送者。
        body = p._fv(1, group_id) + p._fv(2, sender_id) + p._fs(3, target)
        event = sessions[actor].request(group.CANCEL, body, group.CANCEL_ACK)
        forged = case == "group_forged_cancel"
        group.group_ack(event, actor_id, group_id, target, (NON_ERR, group.FORBIDDEN) if forged else NON_ERR)
        control = send()
        _wait(live, lambda: visible(control), "对照消息没有出现在对方离线记录里，群消息链路异常")
        message = "消息被他人撤回了" if forged else "撤回返回成功，但撤回没有生效"
        _wait(live, lambda: visible(target) == forged, message)
        _hold(live, lambda: visible(target), forged, message)


def _chat(live, case, version, record):
    config = live.config
    a, b = config["user_id"], config["user_id2"]
    store, msg_id = live.chats("2"), _new_id(record)
    edited = b"im-security-r3-edited"
    with live.session("") as session:
        if case == "chat_unknown_cancel":
            event = session.request(chat.CHAT_CANCEL, chat.cancel_body(a, b, msg_id), chat.CHAT_CANCEL_ACK)
            chat.require_ack(event, a, msg_id, chat.CHAT_CANCEL_ACK, chat.ERR_CHAT_FORBIDDEN)
            return
        event = session.request(chat.CHAT, chat.chat_body(a, b, msg_id, b"im-security-r3"), chat.CHAT_ACK)
        chat.require_ack(event, a, msg_id, chat.CHAT_ACK, NON_ERR)
        if case == "chat_cancel":
            event = session.request(chat.CHAT_CANCEL, chat.cancel_body(a, b, msg_id), chat.CHAT_CANCEL_ACK)
            chat.require_ack(event, a, msg_id, chat.CHAT_CANCEL_ACK, NON_ERR)
        else:
            body = chat.edit_body(a, b, msg_id, chat.chat_body(a, b, msg_id, edited))
            event = session.request(chat.CHAT_EDIT, body, chat.CHAT_EDIT_ACK)
            chat.require_ack(event, a, msg_id, chat.CHAT_EDIT_ACK, NON_ERR)

        def done(row):
            if row is None:
                return False
            return row.is_cancel == 1 if case == "chat_cancel" else row.is_edit == 1 and row.body.content == edited

        _wait(live, lambda: done(store.read(msg_id, version)), "撤回或编辑返回成功，但没有生效")


def _robot(live, record):
    """包内冒充 B；机器人 ID 不存在，open-api 查不到就丢弃，不会打扰真实机器人。"""
    a, b = live.config["user_id"], live.config["user_id2"]
    msg_id = _new_id(record)
    body = p._fv(1, b) + p._fs(2, "im-security-r3-missing") + p._fb(3, b"im-security-r3") + p._fs(5, msg_id)
    with live.session("") as session:
        parsed = fields(session.request(ROBOT, body, ROBOT_ACK).body, {1: 0, 2: 2, 3: 0, 4: 2})
    require(text(parsed, 4) == msg_id and one(parsed, 3) == NON_ERR, "机器人消息未被受理")
    require(one(parsed, 1) == a, "机器人消息采用了包内填写的发送者")


def _device(live, case, version):
    a, b = live.devices(""), live.devices("2")

    def view(client):
        return client.device_list(version=version).require_success(client.user_id)

    with live.session("") as session_a, live.session("2") as session_b:
        for client in (a, b):
            _wait(live, lambda: view(client).devices, "登录后设备列表仍为空")
        before = [view(client) for client in (a, b)]
        if case == "device_list":
            forged = a.device_list(body_user_id=b.user_id, version=version).require_success(a.user_id, nonempty=True)
            require(forged.fingerprints() == before[0].fingerprints(), "填写他人账号后，设备列表返回的不是本人设备")
            return
        target = next(d.device_token for d in before[1].devices if d.client_type == 2)
        a.kick(target, body_user_id=b.user_id if case == "kick_other_uid" else 0,
               client_type=2, version=version, confirm=True).require_denied()
        _hold(live, lambda: [view(c).fingerprints() for c in (a, b)], [reply.fingerprints() for reply in before],
              "踢设备已被拒绝，但设备发生变化")
        for session in (session_a, session_b):  # 两条连接都还活着
            session.request(HEARTBEAT, b"", HEARTBEAT_ACK)


def _radio(session, command, body, response, user_id, channel_id, msg_id):
    """频道 ACK 可能在入库后由服务端推送，序号与请求不同，按消息 ID 匹配。"""
    session.send(command, body)
    event = session.wait(response, predicate=lambda e: msg_id.encode() in e.body)
    require(event is not None, "未收到频道操作 ACK；不重发")
    _radio_ack(event.body, user_id, channel_id, msg_id)


def _channel(live, version, record):
    """A 发一条 @所有人 再撤回，A 自己能读到作对照，非成员 B 都应读不到。"""
    config, channel_id, a = live.config, live.config["channel_id"], live.config["user_id"]
    member, outsider = live.channel(""), live.channel("2")
    outsider.health(version)  # B 的凭证有效，后面的空结果才说明问题
    msg_id = _new_id(record)

    with live.session("") as session:
        body = p._fv(2, channel_id) + p._fs(3, msg_id) + p._fb(6, b"im-security-r3") + p._fv(10, -1)
        _radio(session, RADIO_CHAT, body, RADIO_CHAT_ACK, a, channel_id, msg_id)
        index = _wait(live, lambda: member.by_id(channel_id, [msg_id], version).require_success().messages,
                      "频道消息没有入库")[0].index
        _wait(live, lambda: any(index in row.indexes for row in member.at_messages(channel_id, version).at_indexes),
              "成员自己读不到刚发的 @所有人")
        for claimed in (config["user_id2"], a):
            require(not outsider.at_messages(channel_id, version, body_user_id=claimed).at_indexes,
                    "非成员读到了频道的 @ 索引")
        body = p._fv(1, a) + p._fv(2, channel_id) + p._fs(3, msg_id)
        _radio(session, RADIO_CANCEL, body, RADIO_CANCEL_ACK, a, channel_id, msg_id)
        _wait(live, lambda: any(msg_id.encode() in row.content
                                for row in member.operation_one(channel_id, version).operations),
              "成员自己读不到刚才的撤回操作")
        for claimed in (config["user_id2"], a):
            require(not outsider.operation_one(channel_id, version, body_user_id=claimed).operations,
                    "非成员读到了频道的操作消息")
            require(all(row.channel_id != channel_id
                        for row in outsider.operations(version, body_user_id=claimed).operations),
                    "非成员在操作消息汇总里读到了该频道")


def run_case(config, case, version, *, live=None, record=lambda *_: None):
    require((case, version) in CASES, "未知场景")
    require_ready(config, case)
    live = live or Live(config)
    live.idle()
    if case in GROUP_CASES:
        _group(live, case, version, record)
    elif case in CHAT_CASES:
        _chat(live, case, version, record)
    elif case in DEVICE_CASES:
        _device(live, case, version)
    elif case == "robot_identity":
        _robot(live, record)
    else:
        _channel(live, version, record)
