"""r3 IM 驱动的本地回归：修复后的行为要通过，每种未修复的行为都要判失败。不访问 dev。"""
from types import SimpleNamespace as NS

import pytest

from im_test import proto_min as p
from im_test import security_r3 as r3
from im_test.security_channel import ChannelMessage
from im_test.security_device import DeviceInfo, DeviceKickReply, DeviceListReply, NON_ERR
from im_test.security_p2_config import P2Blocked, P2Error
from im_test.security_wire import WireEvent
from im_test.tests.security.test_p2_group_unit import Clock, config as p2_config

A, B, GROUP, CHANNEL = 11, 22, 33, 55
INDEX = "a" * 24


def config(**extra):
    result = p2_config()
    result.update({"channel_id": CHANNEL, **extra})
    return result


class Live:
    """按修复后的服务端行为应答；mode 指定退回哪一种未修复的行为。"""

    def __init__(self, cfg, mode=""):
        self.config, self.mode = cfg, mode
        self.clock = Clock()
        self.sleep = self.clock.sleep
        self.group, self.chat_rows, self.online = {}, {}, {}
        self.mentions, self.operations, self.sent = [], [], []

    def idle(self):
        pass

    def session(self, suffix):
        live, me = self, self.config["user_id" + suffix]

        class Session:
            def __enter__(self):
                live.online[me] = DeviceInfo(me, 2, "device-%d" % me, "", 1, "", "")
                return self

            def __exit__(self, *_):
                live.online.pop(me, None)

            def request(self, command, body, response):
                live.sent.append(command)
                return WireEvent(response, live.reply(me, command, p.decode(body)))

            def send(self, command, body):
                live.sent.append(command)
                self.pending = WireEvent(command + 1, live.reply(me, command, p.decode(body)))
                return 1

            def wait(self, command, predicate=None, **_):
                assert self.pending.command == command
                return self.pending if predicate(self.pending) else None

        return Session()

    def reply(self, me, command, packet):
        if command == r3.HEARTBEAT:
            return b""
        if command == r3.ROBOT:
            return p._fv(1, packet[1] if self.mode == "robot_trusts_body" else me) + p._fv(3, NON_ERR) + p._fb(4, packet[5])
        if command == r3.group.CHAT:
            self.group[packet[5].decode()] = me
            return p._fv(1, me) + p._fv(2, GROUP) + p._fb(3, packet[5]) + p._fv(5, NON_ERR)
        if command == r3.group.CANCEL:
            msg, code = packet[3].decode(), NON_ERR
            if self.mode == "group_rejects_fresh":
                code = r3.group.FORBIDDEN
            elif me in (self.group[msg], A) or self.mode == "group_trusts_body":
                if self.mode != "group_ack_only":
                    del self.group[msg]
            return p._fv(1, me) + p._fv(2, GROUP) + p._fs(3, msg) + p._fv(5, code)
        if command == r3.chat.CHAT:
            self.chat_rows[packet[3].decode()] = NS(is_cancel=0, is_edit=0, body=NS(content=packet[7]))
            return p._fv(1, me) + p._fb(2, packet[3]) + p._fv(4, NON_ERR)
        if command in (r3.chat.CHAT_CANCEL, r3.chat.CHAT_EDIT):
            cancel = command == r3.chat.CHAT_CANCEL
            msg = packet[5 if cancel else 3].decode()
            row, code = self.chat_rows.get(msg), NON_ERR
            if self.mode == "chat_rejects_fresh" or (row is None and self.mode != "chat_accepts_unknown"):
                code = r3.chat.ERR_CHAT_FORBIDDEN
            elif row and self.mode != "chat_ack_only":
                if cancel:
                    row.is_cancel = 1
                else:
                    row.is_edit, row.body = 1, NS(content=p.decode(packet[4])[7])
            return p._fv(1, me) + p._fs(2, msg) + p._fv(3, code)
        if command == r3.RADIO_CHAT:
            assert packet[10] == (1 << 64) - 1  # @所有人
            self.mentions.append(packet[3].decode())
            return p._fv(1, me) + p._fv(2, CHANNEL) + p._fb(3, packet[3]) + p._fv(4, 1) + p._fv(5, NON_ERR) + p._fv(8, 9)
        assert command == r3.RADIO_CANCEL
        self.operations.append(ChannelMessage(CHANNEL, "event", b"cancel:" + packet[3], INDEX))
        return p._fv(1, me) + p._fv(2, CHANNEL) + p._fb(3, packet[3]) + p._fv(4, 1) + p._fv(5, NON_ERR)

    def queue(self, suffix, version):
        assert version in ("v1", "v2")
        if self.mode == "group_never_stored":
            return NS(queue=lambda: ())
        me = self.config["user_id" + suffix]
        return NS(queue=lambda: tuple(NS(command=r3.group.DELIVER, msg_id=m) for m, sender in self.group.items() if sender != me))

    def chats(self, suffix):
        return NS(read=lambda msg, version: self.chat_rows.get(msg))

    def devices(self, suffix):
        me = self.config["user_id" + suffix]

        def device_list(body_user_id=None, version="v1"):
            who = body_user_id if body_user_id and self.mode == "list_trusts_body" else me
            return DeviceListReply(200, NON_ERR, tuple(d for uid, d in self.online.items() if uid == who))

        def kick(token, *, body_user_id, client_type, version, confirm):
            assert confirm and client_type == 2 and token == "device-22"
            if self.mode == "kick_trusts_body" and body_user_id:
                self.online.pop(body_user_id)
                return DeviceKickReply(200, 200)
            if self.mode == "kick_rewrites_uid":
                self.online.pop(me)
                return DeviceKickReply(200, 200)
            if self.mode == "kick_denied_but_done":
                self.online.pop(B)
            return DeviceKickReply(403, 403)

        return NS(user_id=me, device_list=device_list, kick=kick)

    def channel(self, suffix):
        me = self.config["user_id" + suffix]

        def allowed(kind):
            return me == A or self.mode == "channel_leaks_" + kind

        def reply(**values):
            return NS(**values, require_success=lambda: NS(**values))

        def by_id(channel, ids, version):
            assert me == A
            return reply(messages=tuple(NS(index=INDEX) for m in ids if m in self.mentions))

        def at_messages(channel, version, body_user_id=None):
            rows = (NS(channel_id=CHANNEL, indexes=(INDEX,)),) if allowed("at") and self.mentions else ()
            return reply(at_indexes=rows)

        def operation_one(channel, version, body_user_id=None):
            return reply(operations=tuple(self.operations) if allowed("one") else ())

        def operations(version, body_user_id=None):
            return reply(operations=tuple(self.operations) if allowed("all") else ())

        def health(version):
            if self.mode == "outsider_token_expired":
                raise r3.ChannelRequestError("HTTP=401")

        return NS(user_id=me, by_id=by_id, at_messages=at_messages, operation_one=operation_one,
                  operations=operations, health=health)


def run(case, mode="", version="v1", cfg=None):
    live, ids = Live(cfg or config(), mode), []
    r3.run_case(live.config, case, version, live=live, record=lambda _, value: ids.append(value))
    return live, ids


@pytest.mark.parametrize("case,version", r3.CASES)
def test_fixed_server_passes_and_leaves_no_session_open(case, version):
    live, ids = run(case, version=version)
    assert not live.online and len(ids) == len(set(ids))


@pytest.mark.parametrize("case,mode,reason", (
    ("group_own_cancel", "group_rejects_fresh", "业务码"), ("group_owner_cancel", "group_rejects_fresh", "业务码"),
    ("group_own_cancel", "group_ack_only", "撤回没有生效"), ("group_own_cancel", "group_never_stored", "对照消息"),
    ("group_forged_cancel", "group_trusts_body", "被他人撤回"),
    ("chat_cancel", "chat_rejects_fresh", "未明确成功"), ("chat_edit", "chat_rejects_fresh", "未明确成功"),
    ("chat_cancel", "chat_ack_only", "没有生效"), ("chat_edit", "chat_ack_only", "没有生效"),
    ("chat_unknown_cancel", "chat_accepts_unknown", "ERR_CHAT_FORBIDDEN"),
    ("robot_identity", "robot_trusts_body", "包内填写的发送者"),
    ("device_list", "list_trusts_body", "其他账号的设备"),
    ("kick_other_uid", "kick_trusts_body", "未明确拒绝"), ("kick_other_uid", "kick_rewrites_uid", "未明确拒绝"),
    ("kick_other_uid", "kick_denied_but_done", "设备发生变化"), ("kick_missing_uid", "kick_rewrites_uid", "未明确拒绝"),
    ("channel_nonmember", "channel_leaks_at", "@ 索引"), ("channel_nonmember", "channel_leaks_one", "操作消息"),
    ("channel_nonmember", "channel_leaks_all", "汇总"), ("channel_nonmember", "outsider_token_expired", "401"),
))
def test_unfixed_behaviour_is_reported_as_failure(case, mode, reason):
    with pytest.raises(r3.FAILURES, match=reason):  # P2Blocked 会被记成跳过，这里不接受
        run(case, mode)


@pytest.mark.parametrize("change,case", (
    ({"target_env": "stg"}, "chat_cancel"), ({"p2_allow_write": False}, "chat_cancel"),
    ({"p2_confirmed": False}, "chat_cancel"), ({"token2": ""}, "chat_cancel"),
    ({"deployment": "unspecified"}, "chat_cancel"), ({"user_id2": A}, "chat_cancel"),
    ({"p2_group": 0}, "group_own_cancel"), ({"p2_owner": B}, "group_own_cancel"),
    ({"channel_id": 0}, "channel_nonmember"),
))
def test_missing_fixture_stops_before_any_request(change, case):
    live = Live(config(**change))
    with pytest.raises((P2Blocked, P2Error)):
        r3.run_case(live.config, case, "v1", live=live)
    assert not live.sent and not live.online


def test_message_cases_do_not_need_group_or_channel():
    run("chat_cancel", cfg=config(p2_group=0, p2_owner=0, channel_id=0))
