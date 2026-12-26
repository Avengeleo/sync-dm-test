"""r3 open-api 驱动的本地回归：内存假服务，按修复后的行为应答，mode 指定退回哪种未修复的行为。"""
import copy
import hashlib
import json

import pytest

from im_test import security_r3_openapi as oa
from im_test.security_p2_config import P2Blocked, P2Error

ENV = {
    "IM_SECURITY_ENV": "dev", "IM_SECURITY_DEPLOYMENT": "b2fec4b",
    "IM_SECURITY_P2_ALLOW_WRITE": "1", "IM_SECURITY_P2_FIXTURE_CONFIRMED": "1",
    "OPEN_SECURITY_BASE_URL": "https://unit.invalid", "OPEN_SECURITY_ACCOUNT": "acc-a",
    "OPEN_SECURITY_PASSWORD": "unit-pass-a", "OPEN_SECURITY_ACCOUNT2": "acc-b", "OPEN_SECURITY_PASSWORD2": "unit-pass-b",
}


class Response:
    def __init__(self, status, payload):
        self.status_code = status
        self.content = (payload if isinstance(payload, bytes) else b"" if payload is None
                        else json.dumps(payload).encode())


class Server:
    def __init__(self, mode=""):
        self.mode, self.attempts, self.serial, self.calls = mode, {}, 100, []
        self.apps = {"dev-a": "app-a", "dev-b": "app-b"}
        self.modules, self.bots = {}, {}

    def post(self, url, data=None, headers=None, timeout=None, allow_redirects=None):
        assert allow_redirects is False and timeout
        path = url[len("https://unit.invalid"):]
        self.calls.append(path)
        if path in ("/openapi/v1/test1", "/openapi/v1/test2"):
            return Response(200, {"code": 200}) if self.mode == "test_routes_alive" else Response(404, b"404 page not found")
        body = json.loads(data)
        code, value = (self.external if path.startswith("/openapi/") else self.portal)(path, body, headers)
        if code is None:
            return Response(200, None)  # del_module 失败时服务端不写响应体
        return Response(200, {"code": code, "message": "msg-%d" % code, "data": value})

    def portal(self, path, body, headers):
        if path == "/inside/login":
            return self.login(body)
        dev = headers.get("Authorization", "").replace("Bearer token-", "")
        if dev not in self.apps or (headers.get("X-Developer-ID") != dev and self.mode != "header_ignored"):
            return 3001, None
        name = path.rsplit("/", 1)[-1]
        if path == "/inside/developer/info":
            return 200, {"developer_id": dev, "secret_key": "secret-" + dev}
        if path == "/inside/mini_progame/list":
            return 200, {"total": 1, "list": [{"app_id": self.apps[dev]}] if self.mode != "no_app" else []}
        if path.startswith("/inside/bot"):
            return self.portal_bot(path, body, dev)
        owned = body["app_id"] == self.apps[dev]
        if name in ("info", "access"):
            return (200, {}) if owned or self.mode == "read_leaks_" + name else (10013, None)
        if name in ("module_list", "module_select_list", "product_list"):
            if not owned and self.mode != "read_leaks_" + name:
                return 20007, None
            rows = [copy.deepcopy(m) for m in self.modules.values() if m["app_id"] == body["app_id"]]
            for row in rows:  # 多语言行没有固定顺序
                row["mini_program_module_list"] = row["mini_program_module_list"][::-1 if self.calls.count(path) % 2 else 1]
            return 200, {"total": len(rows), "list": rows if name == "module_list" else []}
        if name == "add_module":
            assert len(body["mini_program_module_list"]) == 5 and body["is_enable"] == 2
            self.serial += 1
            self.modules[str(self.serial)] = {**body, "template_id": str(self.serial)}
            return 200, None
        writable = owned or self.mode == "write_trusts_app"
        row = self.modules.get(body["template_id"])
        same_app = row is not None and (row["app_id"] == body["app_id"] or self.mode == "write_ignores_app_of_template")
        if name == "edit_module":
            if not writable:
                return 20005, None
            if same_app:
                row["sort"] = body["sort"]
            return 200, None
        if name == "del_module":
            if not writable:
                return None, None
            if same_app:
                del self.modules[body["template_id"]]
            return 200, None
        assert name == "del_product" and body["template_id"] == "0"
        return (200 if writable else 20005), None

    def login(self, body):
        account, passwords = body["account"], {"acc-a": "unit-pass-a", "acc-b": "unit-pass-b"}
        self.attempts[account] = self.attempts.get(account, 0) + 1
        if self.attempts[account] > 10 and self.mode != "login_unlimited":
            return 5012, None
        if account not in passwords:
            return (5001 if self.mode == "login_reveals_account" else 5002), None
        if passwords[account] != body["password"]:
            return 5002, None
        self.attempts.pop(account)
        dev = "dev-" + account[-1]
        return 200, {"developer_id": dev, "token": "token-" + dev}

    def portal_bot(self, path, body, dev):
        if path == "/inside/bot/list":
            who = body.get("developer_id") or dev if self.mode == "bot_list_trusts_body" else dev
            return 200, {"list": [copy.deepcopy(b) for b in self.bots.values() if b["dev"] == who]}
        if path == "/inside/bot/save":
            if not body.get("id"):
                self.serial += 1
                bot_id = "bot-%d" % self.serial
                self.bots[bot_id] = {"bot_id": bot_id, "bot_name": body["bot_name"], "bot_token": "tok-" + bot_id, "dev": dev}
                return 200, None
            row = self.bots.get(body["id"])
            if row is None or (row["dev"] != dev and self.mode != "bot_save_trusts_id"):
                return 10013, None
            if body.get("is_del"):
                del self.bots[body["id"]]
            else:
                row["bot_name"] = body["bot_name"]
            return 200, None
        owned = self.bots[body["robot_id"]]["dev"] == dev
        return (200, []) if owned or self.mode == "bot_read_leaks" else (10013, None)

    def external(self, path, body, headers):
        assert path == "/openapi/v1/bot/relation/list" and body == {"payload": "not-hex"}
        if not headers.get("X-SIGN"):
            return 10011, None
        bot, dev = self.bots[headers["X-APPID"]], headers["X-DEVELOPER-ID"]
        if headers["X-REQUEST-TYPE"] == "bot" and headers["X-ACESS-TOKEN"] != bot["bot_token"]:
            return 10010, None
        names = ("X-ACESS-TOKEN", "X-APPID", "X-DEVELOPER-ID", "X-REQUEST-TYPE", "X-TIMESTAMP")
        text = "&".join("%s=%s" % (n, headers[n]) for n in names) + "&" + json.dumps(body) + "&secret_key=secret-" + dev
        if hashlib.sha256(text.encode()).hexdigest().upper() != headers["X-SIGN"]:
            return 10011, None
        if bot["dev"] != dev and self.mode != "external_ignores_owner":
            return 10013, None
        return 10016, None  # 通过归属校验后，因 payload 不是密文被业务层拒绝


def run(case, mode="", **env):
    server = Server(mode)
    oa.run_case(oa.load_config({**ENV, **env}), case, post=server.post)
    return server


@pytest.mark.parametrize("case", oa.CASES)
def test_fixed_server_passes_and_temporary_data_is_removed(case):
    server = run(case)
    assert not server.modules and not server.bots


@pytest.mark.parametrize("case,mode,reason", (
    ("login_same_error", "login_reveals_account", "账号是否存在"),
    ("login_lock", "login_unlimited", "第 11 次"),
    ("session_binding", "header_ignored", "开发者 ID"),
    ("app_read", "read_leaks_info", "info"), ("app_read", "read_leaks_access", "access"),
    ("app_read", "read_leaks_module_list", "module_list"),
    ("app_read", "read_leaks_module_select_list", "module_select_list"),
    ("app_read", "read_leaks_product_list", "product_list"),
    ("app_write", "write_trusts_app", "他人小程序"),
    ("app_write", "write_ignores_app_of_template", "模块被改动"),
    ("bot_portal", "bot_list_trusts_body", "机器人列表"), ("bot_portal", "bot_read_leaks", "fixed_msg/list"),
    ("bot_portal", "bot_save_trusts_id", "bot/save"),
    ("bot_openapi", "external_ignores_owner", "他人机器人"),
    ("removed_routes", "test_routes_alive", "test1"),
))
def test_unfixed_behaviour_is_reported_as_failure(case, mode, reason):
    with pytest.raises(P2Error, match=reason):
        run(case, mode)


def test_failure_still_removes_temporary_data():
    for case, mode in (("app_write", "write_ignores_app_of_template"), ("bot_portal", "bot_read_leaks")):
        server = Server(mode)
        with pytest.raises(P2Error):
            oa.run_case(oa.load_config(ENV), case, post=server.post)
        assert not server.modules and not server.bots


def test_leftover_temporary_data_is_always_reported():
    class Stuck(Server):
        def portal_bot(self, path, body, dev):
            return (5010, None) if body.get("is_del") and self.bots[body["id"]]["dev"] == dev else super().portal_bot(path, body, dev)
    for mode in ("", "bot_read_leaks"):
        server = Stuck(mode)
        with pytest.raises(P2Error, match="人工清理：bot-101"):
            oa.run_case(oa.load_config(ENV), "bot_portal", post=server.post)


def test_non_json_success_is_a_failure():
    class Page:
        status_code, content = 200, b"<html>login</html>"
    with pytest.raises(P2Error, match="不是 JSON"):
        oa.run_case(oa.load_config(ENV), "removed_routes", post=lambda url, **kwargs: Page())


def test_account_without_mini_program_is_blocked_not_passed():
    with pytest.raises(P2Blocked, match="没有小程序"):
        run("app_read", "no_app")


@pytest.mark.parametrize("change", (
    {"IM_SECURITY_ENV": "stg"}, {"IM_SECURITY_P2_ALLOW_WRITE": "0"}, {"IM_SECURITY_P2_FIXTURE_CONFIRMED": "0"},
    {"OPEN_SECURITY_BASE_URL": ""}, {"OPEN_SECURITY_BASE_URL": "https://user:pw@unit.invalid"},
    {"OPEN_SECURITY_PASSWORD2": ""}, {"OPEN_SECURITY_ACCOUNT2": "acc-a"}, {"IM_SECURITY_DEPLOYMENT": ""},
))
def test_bad_config_stops_before_any_request(change):
    server = Server()
    with pytest.raises((P2Blocked, P2Error)) as error:
        oa.run_case(oa.load_config({**ENV, **change}), "app_read", post=server.post)
    assert not server.calls and "unit-pass" not in str(error.value)


def test_transport_errors_never_show_credentials():
    def broken(url, **kwargs):
        raise RuntimeError(str(kwargs))
    with pytest.raises(P2Error) as error:
        oa.run_case(oa.load_config(ENV), "session_binding", post=broken)
    assert "unit-pass" not in str(error.value) and error.value.__cause__ is None
    assert "unit-pass" not in repr(oa.load_config(ENV))
