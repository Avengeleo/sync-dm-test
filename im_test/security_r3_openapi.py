"""安全报告 r3 的补充自测（open-api 部分）。

用两个 dev 开发者账号互相越权访问。模块和机器人都由脚本临时创建，结束时删除，
不修改账号里已有的数据；每个请求只发一次。
"""
import hashlib
import json
import os
import time
from urllib.parse import urlsplit
import uuid

import requests

from im_test.security_config import SecurityConfig
from im_test.security_p2_config import P2Blocked, P2Error, require
from im_test.run_security_44_45 import SecurityRunError, _safe_deployment

CASES = ("login_same_error", "login_lock", "session_binding", "app_read", "app_write",
         "bot_portal", "bot_openapi", "removed_routes")
OK, TOKEN_INVALID, LOGIN_FAILED, LOGIN_LOCKED = 200, 3001, 5002, 5012
BAD_TOKEN, BAD_SIGN, NOT_OWNED, BAD_PAYLOAD = 10010, 10011, 10013, 10016
EDIT_FAILED, LIST_FAILED = 20005, 20007
APP = "/inside/mini_progame/"
# 读接口 → 越权时应返回的业务码
APP_READS = {APP + "info": NOT_OWNED, "/inside/developer/access": NOT_OWNED, APP + "module_list": LIST_FAILED,
             APP + "module_select_list": LIST_FAILED, APP + "product_list": LIST_FAILED}


def load_config(environ=None):
    env = os.environ if environ is None else environ

    def value(name):
        return env.get(name, "").strip()

    return SecurityConfig(
        env=value("IM_SECURITY_ENV").lower(), deployment=value("IM_SECURITY_DEPLOYMENT"),
        allowed=value("IM_SECURITY_P2_ALLOW_WRITE") == "1" and value("IM_SECURITY_P2_FIXTURE_CONFIRMED") == "1",
        base=value("OPEN_SECURITY_BASE_URL").rstrip("/"),
        accounts=tuple((value("OPEN_SECURITY_ACCOUNT" + s), value("OPEN_SECURITY_PASSWORD" + s)) for s in ("", "2")),
    )


def require_ready(config):
    if config["env"] != "dev":
        raise P2Blocked("只在 dev 运行，请设置 IM_SECURITY_ENV=dev")
    if not config["allowed"]:
        raise P2Blocked("未同时给出写许可和专用账号确认")
    try:
        _safe_deployment(config["deployment"])
    except SecurityRunError:
        raise P2Blocked("缺少实际部署版本") from None
    if not config["base"] or not all(part for account in config["accounts"] for part in account):
        raise P2Blocked("缺少 open-api 地址或两个开发者账号")
    parsed = urlsplit(config["base"])
    require(parsed.scheme in ("http", "https") and parsed.hostname and parsed.username is None
            and not parsed.query and not parsed.fragment, "open-api 地址格式不正确")
    require(config["accounts"][0][0] != config["accounts"][1][0], "两个开发者账号必须不同")


class Api:
    def __init__(self, base, post):
        self._base, self._post = base, post

    def call(self, path, body, headers=None):
        """返回 (HTTP 状态码, 业务码, data, message)；没有响应体时业务码为 None。"""
        raw = json.dumps(body).encode()
        try:
            response = self._post(self._base + path, data=raw, timeout=15, allow_redirects=False,
                                  headers={"Content-Type": "application/json", **(headers or {})})
            status = response.status_code
            payload = json.loads(response.content) if status == 200 and response.content else {}
        except Exception:
            raise P2Error("open-api 请求失败或返回的不是 JSON：" + path) from None
        payload = payload if isinstance(payload, dict) else {}
        return status, payload.get("code"), payload.get("data"), payload.get("message")

    def login(self, account, password):
        return self.call("/inside/login", {"account": account, "password": password})


class Developer:
    def __init__(self, api, account, password, label):
        self.api, self.label = api, label
        _, code, data, _ = api.login(account, password)
        if code != OK or not data.get("token"):
            raise P2Blocked("开发者账号 %s 登录失败，业务码 %s" % (label, code))
        self.id = data["developer_id"]
        self.headers = {"Authorization": "Bearer " + data["token"], "X-Developer-ID": self.id}

    def code(self, path, body):
        return self.api.call(path, body, self.headers)[1]

    def data(self, path, body):
        _, code, data, _ = self.api.call(path, body, self.headers)
        require(code == OK, "账号 %s 访问自己的数据失败：%s，业务码 %s" % (self.label, path, code))
        return data

    def app(self):
        rows = (self.data(APP + "list", {"page": 1, "size": 10}) or {}).get("list") or []
        if not rows:
            raise P2Blocked("开发者账号 %s 没有小程序，请先在 dev 开放平台建一个" % self.label)
        return rows[0]["app_id"]

    def modules(self, app_id):
        rows = (self.data(APP + "module_list", {"app_id": app_id, "page": 1, "size": 500}) or {}).get("list") or []
        for row in rows:  # 多语言行没有固定顺序，排好再比较
            row["mini_program_module_list"].sort(key=lambda text: text["lang"])
        return {row["template_id"]: row for row in rows}

    def bots(self, **extra):
        rows = (self.data("/inside/bot/list", {"page_num": 1, "page_size": 100, **extra}) or {}).get("list") or []
        return {row["bot_id"]: row for row in rows}


class Temporary:
    """临时创建一条数据，退出时由所有者删除。"""

    def __init__(self, create, find, remove, what):
        self._create, self._find, self._remove, self._what = create, find, remove, what

    def __enter__(self):
        self._create()
        self.id = self._find()
        require(self.id is not None, "临时%s创建后没有查到，请人工检查 im-security-r3 开头的数据" % self._what)
        return self.id

    def __exit__(self, kind, error, _):
        try:
            self._remove(self.id)
            left = self._find() is not None
        except P2Error:
            left = True
        if left:
            reason = str(error) + "；" if isinstance(error, P2Error) else ""
            raise P2Error("%s临时%s没有删掉，请人工清理：%s" % (reason, self._what, self.id)) from None


def _name():
    return "im-security-r3-" + uuid.uuid4().hex[:8]


def _module(owner, app_id):
    name = _name()
    texts = [{"module_name": name, "module_introduce": name, "lang": lang} for lang in range(1, 6)]
    return Temporary(
        lambda: owner.data(APP + "add_module", {"app_id": app_id, "sort": 1, "is_enable": 2, "mini_program_module_list": texts}),
        lambda: next((key for key, row in owner.modules(app_id).items()
                      if any(t["module_name"] == name for t in row["mini_program_module_list"])), None),
        lambda key: owner.data(APP + "del_module", {"app_id": app_id, "template_id": key}), "模块")


def _bot(owner):
    name = _name()
    return Temporary(
        lambda: owner.data("/inside/bot/save", {"bot_name": name, "describe_info": name}),
        lambda: next((key for key, row in owner.bots().items() if row["bot_name"] == name), None),
        lambda key: owner.data("/inside/bot/save", {"id": key, "bot_name": name, "is_del": True}), "机器人")


def _login_same_error(api, config):
    missing = api.login(_name(), "wrong-password")
    wrong = api.login(config["accounts"][0][0], "wrong-" + uuid.uuid4().hex)
    Developer(api, *config["accounts"][0], "A")  # 正确登录，清掉刚才那次失败计数
    require(missing[1] == wrong[1] == LOGIN_FAILED and missing[3] == wrong[3],
            "登录报错能区分账号是否存在：业务码 %s / %s" % (missing[1], wrong[1]))


def _login_lock(api, config):
    account = _name()  # 用不存在的账号，不会锁住真实账号
    codes = [api.login(account, "wrong-password")[1] for _ in range(11)]
    require(codes[:10] == [LOGIN_FAILED] * 10, "前 10 次失败的业务码不是 5002：%s" % codes)
    require(codes[10] == LOGIN_LOCKED, "第 11 次仍未被限制，业务码 %s" % codes[10])


def _session_binding(api, a, b):
    path, body = APP + "list", {"page": 1, "size": 1}
    require(a.code(path, body) == OK, "账号 A 用自己的登录态访问失败")
    for headers in ({**a.headers, "X-Developer-ID": b.id}, {"X-Developer-ID": a.id}):
        code = api.call(path, body, headers)[1]
        require(code == TOKEN_INVALID, "登录态没有和开发者 ID 绑定，业务码 %s" % code)


def _app_read(a, b):
    a.app()
    app_id = b.app()
    for path, denied in APP_READS.items():
        body = {"app_id": app_id, "page": 1, "size": 10}
        b.data(path, body)  # 所有者先读一次，顺带写入缓存，验证缓存命中时也会校验归属
        code = a.code(path, body)
        require(code == denied, "能读到他人小程序：%s，业务码 %s" % (path, code))


def _app_write(a, b):
    own, app_id = a.app(), b.app()
    with _module(b, app_id) as template_id:
        before = b.modules(app_id)[template_id]
        change = {"template_id": template_id, "sort": 99}
        code = a.code(APP + "edit_module", {**change, "app_id": app_id})
        require(code == EDIT_FAILED, "能修改他人小程序的模块，业务码 %s" % code)
        code = a.code(APP + "del_module", {"template_id": template_id, "app_id": app_id})
        require(code != OK, "能删除他人小程序的模块")
        code = a.code(APP + "del_product", {"template_id": "0", "app_id": app_id})  # 0 不对应任何商品
        require(code == EDIT_FAILED, "能删除他人小程序的商品，业务码 %s" % code)
        # 用自己的 app_id 搭配他人的模块 ID：返回什么都可以，数据不能变
        a.code(APP + "edit_module", {**change, "app_id": own})
        a.code(APP + "del_module", {"template_id": template_id, "app_id": own})
        require(b.modules(app_id).get(template_id) == before, "他人的模块被改动了")


def _bot_portal(a, b):
    with _bot(b) as bot_id:
        require(bot_id not in a.bots() and bot_id not in a.bots(developer_id=b.id), "机器人列表包含他人的机器人")
        for path in ("fixed_msg/list", "fixed_msg/list_all", "related_group/list"):
            body = {"robot_id": bot_id, "page": 1, "page_size": 10}
            b.data("/inside/bot/" + path, body)
            code = a.code("/inside/bot/" + path, body)
            require(code == NOT_OWNED, "能读到他人机器人的数据：%s，业务码 %s" % (path, code))
        before = b.bots()[bot_id]
        for change in ({"bot_name": "changed"}, {"bot_name": "changed", "is_del": True}):
            code = a.code("/inside/bot/save", {"id": bot_id, **change})
            require(code == NOT_OWNED, "能修改他人的机器人：bot/save，业务码 %s" % code)
        require(b.bots().get(bot_id) == before, "他人的机器人被改动了")


def _signed(api, developer_id, secret, bot_id, token, kind, tamper=False):
    body = {"payload": "not-hex"}  # 只为走到归属校验之后，业务层会因无法解密而拒绝，不会读到数据
    values = {"X-ACESS-TOKEN": token, "X-APPID": bot_id, "X-DEVELOPER-ID": developer_id,
              "X-REQUEST-TYPE": kind, "X-TIMESTAMP": str(int(time.time()))}
    text = "&".join("%s=%s" % item for item in values.items()) + "&" + json.dumps(body) + "&secret_key=" + secret
    sign = hashlib.sha256(text.encode()).hexdigest().upper()
    return api.call("/openapi/v1/bot/relation/list", body, {**values, "X-SIGN": "0" * 64 if tamper else sign})[1]


def _bot_openapi(api, a, b):
    secret = a.data("/inside/developer/info", {})["secret_key"]
    with _bot(a) as own, _bot(b) as other:
        own_token, other_token = a.bots()[own]["bot_token"], b.bots()[other]["bot_token"]
        checks = (
            ("自己的机器人", own, own_token, "bot", False, BAD_PAYLOAD),
            ("签名错误", own, own_token, "bot", True, BAD_SIGN),
            ("他人机器人配自己的 token", other, own_token, "bot", False, BAD_TOKEN),
            ("他人机器人和它的 token", other, other_token, "bot", False, NOT_OWNED),
            ("他人机器人，声明 special_cases 跳过 token 校验", other, own_token, "special_cases", False, NOT_OWNED),
        )
        for what, bot_id, token, kind, tamper, expected in checks:
            code = _signed(api, a.id, secret, bot_id, token, kind, tamper)
            require(code == expected, "%s：期望业务码 %s，实际 %s" % (what, expected, code))


def _removed_routes(api):
    status, code, _, _ = api.call("/openapi/v1/bot/relation/list", {"payload": "not-hex"})
    require(status == 200 and code is not None, "对照接口不可用，无法判断测试路由是否已删除")
    for name in ("test1", "test2"):
        status, code, _, _ = api.call("/openapi/v1/" + name, {})
        require(status == 404, "测试路由 %s 还在：HTTP %s，业务码 %s" % (name, status, code))


def run_case(config, case, post=requests.post):
    require(case in CASES, "未知场景")
    require_ready(config)
    api = Api(config["base"], post)
    if case == "login_same_error":
        return _login_same_error(api, config)
    if case == "login_lock":
        return _login_lock(api, config)
    if case == "removed_routes":
        return _removed_routes(api)
    a, b = (Developer(api, *account, label) for account, label in zip(config["accounts"], "AB"))
    require(a.id != b.id, "两个账号属于同一个开发者，无法验证越权")
    if case in ("session_binding", "bot_openapi"):
        return {"session_binding": _session_binding, "bot_openapi": _bot_openapi}[case](api, a, b)
    return {"app_read": _app_read, "app_write": _app_write, "bot_portal": _bot_portal}[case](a, b)
