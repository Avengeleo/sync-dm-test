"""r3 身份校验驱动的本地回归：修复后的行为要通过，每种未修复的行为都要判失败。不访问 dev。"""
from types import SimpleNamespace as NS

import pytest

from im_test import proto_min as p
from im_test import security_group_p2 as g
from im_test import security_r3 as r3
from im_test import security_r3_identity as i
from im_test.security_channel import ChannelMessage
from im_test.security_device import NON_ERR
from im_test.security_p2_config import P2Blocked, P2Error
from im_test.security_wire import WireEvent
from im_test.tests.security.test_p2_group_unit import Clock, config as p2_config

A, B, GROUP, CHANNEL = 11, 22, 33, 55
WEB, PC = 2, 1


def config(**extra):
    return {**p2_config(), "r3_channel": CHANNEL, **extra}


class Live:
    """按修复后的服务端行为应答；mode 指定退回哪一种未修复的行为。"""

    def __init__(self, cfg, mode=""):
        self.config, self.mode, self.clock = cfg, mode, Clock()
        self.sleep = self.clock.sleep
        self.online, self.sent, self.channel_rows, self.group_rows = {}, [], {}, {}

    def idle(self):
        pass

    def session(self, suffix, client_type=WEB):
        live, me = self, self.config["user_id" + suffix]

        class Session:
            def __enter__(self):
                self.inbox = live.online[me, client_type] = []
                return self

            def __exit__(self, *_):
                live.online.pop((me, client_type))

            def send(self, command, body):
                live.sent.append(command)
                reply = live.reply(me, client_type, command, p.decode(body))
                self.inbox.append(WireEvent(r3.RADIO_CHAT_ACK if command == r3.RADIO_CHAT else command + 1, reply))

            def request(self, command, body, response):
                self.send(command, body)
                assert self.inbox[-1].command == response
                return self.inbox.pop()

            def wait(self, command, timeout=None, predicate=None):
                for event in self.inbox:
                    if event.command == command and predicate(event):
                        self.inbox.remove(event)
                        return event
                live.sleep(timeout or live.config["timeout"])
                return None

        return Session()

    def push(self, users, command, body):
        for (user, _), inbox in self.online.items():
            if user in users:
                inbox.append(WireEvent(command, body))

    def reply(self, me, client_type, command, packet):
        if command in (g.CHAT, i.GROUP_EDIT):
            return self.group_reply(me, command, packet)
        if command in [c for c, _ in i.SYNC.values()]:
            target = packet[1] if self.mode == "sync_trusts_body" else me
            deliver = dict(i.SYNC.values())[command]
            tail = b"".join(p._fv(n, v) if isinstance(v, int) else p._fb(n, v) for n, v in packet.items() if n != 1)
            if (target, WEB) in self.online and self.mode != "sync_never_sent":
                self.online[target, WEB].append(WireEvent(deliver, p._fv(1, target) + tail))
            return p._fv(1, NON_ERR)
        return self.channel_reply(me, command, packet)

    def channel_reply(self, me, command, packet):
        msg = packet[3]
        ack = lambda code: p._fv(1, me) + p._fv(2, CHANNEL) + p._fb(3, msg) + p._fv(4, 1) + p._fv(5, code)
        if command == r3.RADIO_CHAT:
            for row in self.channel_rows.values():
                row.stored = True  # 后一条发出时，前面的都已经处理完
            if self.mode != "channel_never_stored" or not self.channel_rows:
                self.channel_rows[msg] = NS(sender=me, operation=0, edit=0, content=packet[6], stored=False)
            return ack(NON_ERR)
        row = self.channel_rows[msg]
        allowed = me == A if command == i.RADIO_ADMIN_CANCEL else me in (row.sender, A)
        if self.mode == "channel_admin_denied" and me != row.sender:
            allowed = False
        if self.mode in ("channel_unchecked", "channel_checked_too_late"):
            job_allowed, srv_allowed = True, allowed or self.mode == "channel_unchecked" or not row.stored
        else:
            job_allowed, srv_allowed = allowed, allowed or not row.stored
        if self.mode == "channel_rejects_fresh" and not row.stored:
            srv_allowed = False
        if self.mode == "channel_deny_but_push" and not srv_allowed:
            self.push({A, B} - {me}, i.PUSH[command], msg)
        if self.mode == "channel_deny_wrong_code" and not srv_allowed:
            return ack(0x8202)
        if not srv_allowed:
            return ack(i.ERR_RADIO_ADMIN)
        if job_allowed and self.mode != "channel_ack_only":
            body = msg
            if command == i.RADIO_EDIT:
                inner = p.decode(packet[4])
                row.edit, row.content = 1, inner[6]
                sender = inner[1] if self.mode == "channel_push_trusts_body" else row.sender
                body = p._fv(1, sender) + p._fv(2, CHANNEL) + p._fb(3, msg) + p._fb(6, inner[6])
            else:
                row.operation = 1 if command == i.RADIO_ADMIN_CANCEL else 2
            if self.mode != "channel_never_pushed":
                self.push({A, B} - {me}, i.PUSH[command], body)
        return ack(NON_ERR)

    def group_reply(self, me, command, packet):
        msg = packet[5 if command == g.CHAT else 3]
        ack = p._fv(1, me) + p._fv(2, GROUP) + p._fb(3, msg) + p._fv(5, NON_ERR)
        if command == g.CHAT:
            self.group_rows[msg] = NS(sender=me, body=p._fv(1, GROUP) + p._fv(2, me) + p._fb(5, msg) + p._fb(8, packet[8]))
            return ack
        row, inner = self.group_rows[msg], p.decode(packet[4])
        bound = p._fv(1, GROUP) + p._fv(2, me) + p._fb(5, msg) + p._fb(8, inner[8])
        if row.sender == me:
            body = packet[4] if self.mode in ("group_trusts_inner", "group_row_trusts_inner") else bound
            row.body = body
            if self.mode != "group_never_pushed":
                self.push({A, B} - {me}, i.GROUP_EDIT, bound if self.mode == "group_row_trusts_inner" else body)
        elif self.mode == "group_pushes_others":
            self.push({A, B} - {me}, i.GROUP_EDIT, packet[4])
        elif self.mode == "group_edits_others":
            row.body = packet[4]
        return ack

    def queue(self, suffix, version):
        me = self.config["user_id" + suffix]
        return NS(queue=lambda: tuple(NS(command=g.DELIVER, msg_id=m.decode(), raw=p._fb(2, r.body))
                                      for m, r in self.group_rows.items() if r.sender != me))

    def channel(self, suffix):
        def by_id(channel, ids, version):
            assert channel == CHANNEL
            rows = [self.channel_rows.get(m.encode()) for m in ids]
            messages = tuple(ChannelMessage(CHANNEL, m, r.content, "", 0, r.sender, r.operation, r.edit)
                             for m, r in zip(ids, rows) if r)
            return NS(require_success=lambda: NS(messages=messages))
        return NS(by_id=by_id)

    def devices(self, suffix):
        me = self.config["user_id" + suffix]
        devices = [NS(client_type=kind) for user, kind in self.online if user == me]
        reply = NS(devices=() if self.mode == "never_online" else devices)
        return NS(user_id=me, device_list=lambda version: NS(require_success=lambda uid: reply))

    def calls(self, suffix, version):
        def request(kind, channel, call_type, peer=0, group_id=0):
            denied = i.ERR_CHAT_PARAMETER if kind == "agora" else 0
            if call_type == i.GROUP:
                return denied if self.mode == "call_group_denied" else NON_ERR
            assert peer == B
            if channel == str(GROUP):
                return {"call_allows_group_id": NON_ERR, "call_wrong_code": 0x8002}.get(self.mode, denied)
            if self.mode == "call_p2p_denied" or (self.mode == "call_number_denied" and channel.isdigit()):
                return denied
            return NON_ERR
        return NS(request=request)


def run(case, mode="", version="v1", cfg=None):
    live, ids = Live(cfg or config(), mode), []
    i.run_case(live.config, case, version, live=live, record=lambda _, value: ids.append(value))
    return live, ids


@pytest.mark.parametrize("case,version", i.CASES)
def test_fixed_server_passes_and_leaves_no_session_open(case, version):
    live, ids = run(case, version=version)
    assert not live.online and len(ids) == len(set(ids))


ALLOWED = [c for c in i.CHANNEL_CASES if "forged" not in c]
FORGED = [c for c in i.CHANNEL_CASES if "forged" in c]


@pytest.mark.parametrize("case,mode,reason", [
    *[(c, "channel_unchecked", "没有返回无权限") for c in FORGED],
    *[(c, "channel_checked_too_late", "被普通成员撤回或编辑") for c in FORGED],
    *[(c, "channel_deny_but_push", "推送给了在线成员") for c in FORGED],
    *[(c, "channel_deny_wrong_code", "没有返回无权限") for c in FORGED],
    *[(c, "channel_never_stored", "对照消息") for c in FORGED],
    *[(c, "channel_rejects_fresh", "0x8504") for c in ALLOWED],
    *[(c, "channel_ack_only", "没有生效") for c in ALLOWED],
    *[(c, "channel_never_pushed", "没有收到撤回或编辑的推送") for c in ALLOWED],
    ("channel_admin_cancel", "channel_admin_denied", "没有生效"),
    ("channel_admin_edit", "channel_admin_denied", "没有生效"),
    ("channel_own_edit", "channel_push_trusts_body", "不是原消息的发送者"),
    ("channel_admin_edit", "channel_push_trusts_body", "不是原消息的发送者"),
    ("group_edit_other", "group_pushes_others", "推送给了在线成员"),
    ("group_edit_other", "group_edits_others", "被他人编辑"),
    ("group_edit_other", "group_never_pushed", "没有收到推送"),
    ("group_edit_own", "group_never_pushed", "没有收到推送"),
    ("group_edit_own", "group_trusts_inner", "推送采用了内层"),
    ("group_edit_own", "group_row_trusts_inner", "离线记录采用了内层"),
    *[(c, mode, reason) for c in i.CALL_CASES for mode, reason in (
        ("call_allows_group_id", "仍然拿到了 token"), ("call_wrong_code", "不对"), ("call_p2p_denied", "单聊通话拿不到"),
        ("call_number_denied", "单聊通话拿不到"), ("call_group_denied", "群通话 token"))],
    *[(c, mode, reason) for c in i.SYNC for mode, reason in (
        ("sync_trusts_body", "包内填写的账号"), ("sync_never_sent", "网页端没有收到"), ("never_online", "没有本次连接"))],
])
def test_unfixed_behaviour_is_reported_as_failure(case, mode, reason):
    with pytest.raises(r3.FAILURES, match=reason):  # P2Blocked 会被记成跳过，这里不接受
        run(case, mode)


@pytest.mark.parametrize("change,case", (
    ({"target_env": "stg"}, "call_token_agora"), ({"p2_allow_write": False}, "read_sync_call"),
    ({"token2": ""}, "read_sync_call"), ({"r3_channel": 0}, "channel_own_cancel"), ({"r3_channel": 0}, "read_sync_channel"),
    ({"p2_group": 0}, "group_edit_own"), ({"p2_group": 0}, "call_token_agora"), ({"p2_owner": B}, "group_edit_other"),
))
def test_missing_fixture_stops_before_any_request(change, case):
    live = Live(config(**change))
    with pytest.raises((P2Blocked, P2Error)):
        i.run_case(live.config, case, "v1", live=live)
    assert not live.sent and not live.online


def test_cases_only_need_their_own_fixture():
    run("read_sync_call", cfg=config(p2_group=0, p2_owner=0, r3_channel=0))
    run("channel_own_edit", cfg=config(p2_group=0, p2_owner=0))
    run("group_edit_own", cfg=config(r3_channel=0))


def tokens(status, body, content_type="application/x-protobuf"):
    calls = []

    def post(url, **kwargs):
        calls.append((url, p.decode(kwargs["data"]), kwargs["headers"]))
        return NS(status_code=status, content=body, headers={"Content-Type": content_type})

    return calls, i.CallTokenClient(config(), "", "v2", post=post)


def test_call_token_request_matches_the_proto():
    calls, client = tokens(200, p._fs(2, "call-secret") + p._fv(10, NON_ERR))
    assert client.request("agora", "33", i.P2P, peer=B) == NON_ERR
    url, packet, headers = calls[0]
    assert url == "https://unit.invalid/signal/v2/agora_token" and headers["Authorization"] == "secret-a:11"
    assert packet == {1: b"33", 5: i.P2P, 6: B, 7: 0}
    calls, client = tokens(200, p._fs(1, "33") + p._fs(2, "call-secret"))
    assert client.request("livekit", "33", i.GROUP, group_id=GROUP) == NON_ERR
    assert calls[0][0].endswith("/signal/v2/livekit_token") and calls[0][1] == {1: b"33", 3: i.GROUP, 4: 0, 5: GROUP}
    assert "secret" not in repr(client)


@pytest.mark.parametrize("kind,status,body,content_type,code", (
    ("agora", 200, p._fv(10, 0x8203) + p._fs(11, "denied"), "application/x-protobuf", 0x8203),
    ("livekit", 400, b"", "application/x-protobuf", 0),
    ("livekit", 200, b'{"code":10001}', "application/json", 0),
))
def test_call_token_denial(kind, status, body, content_type, code):
    assert tokens(status, body, content_type)[1].request(kind, "33", i.P2P, peer=B) == code


@pytest.mark.parametrize("kind,status,body,content_type", (
    ("agora", 401, b"", "application/x-protobuf"), ("agora", 502, b"<html>", "text/html"),
    ("agora", 200, p._fs(2, "call-secret") + p._fv(10, 0x8203), "application/x-protobuf"),
    ("agora", 200, p._fv(10, NON_ERR), "application/x-protobuf"),
    ("livekit", 401, b"", "application/x-protobuf"), ("livekit", 200, b"", "application/x-protobuf"),
))
def test_call_token_broken_reply_is_never_a_denial(kind, status, body, content_type):
    with pytest.raises(r3.FAILURES) as caught:
        tokens(status, body, content_type)[1].request(kind, "33", i.P2P, peer=B)
    assert "secret" not in str(caught.value)
