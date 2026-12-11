"""B-12 / F5：BI 客服取附件直传凭证（方案 A，2026-12-08）。只取凭证，不上传任何对象。

接口：POST /cs/admin/v1/file/credentials，请求 {"kind": "image" | "voice" | "file" | "video"}
（video 2026-12-11 放开，传单聊视频桶，需 sync-dm-im assistant-gateway 带 KindVideo 的版本、运维配 buckets.video）
（bi 模式经 bi-api 反代 /admin/cs/admin/v1/...，bi-api 不用改）。
对应 sync-dm-im 65eeae2（develop 754d2bf）的 assistant-gateway/handler/upload.go。

口径：
- kind 不合法 → 40001，先于客服校验。
- 不是已绑定客服 → 40301（AgentMe 原样转出）。非客服账号见 conftest 的 non_agent_client。
- 没配 Cognito 身份池或这类附件的桶 → 50301「附件上传暂不可用」。dev 运维配好之前（附件联调待办 O-1、O-2）
  客服用例会跳过并提示。
- 成功：accessKeyId、secretKey、sessionToken、expiration（unix 秒，签发后约 1 小时）、bucket、region、
  keyPrefix（以 / 结尾）、dnsPoint，响应头 Cache-Control: no-store。

返回体里有临时密钥：用例只断言字段在不在、格式对不对，断言信息里只放字段名，不打印值。
对应验收 19、21（附件地址鉴权的 BI 侧）。
"""

import time

import pytest

from cs_test.client import CS_OK

pytestmark = [pytest.mark.cs]

CODE_PARAM_INVALID = 40001
CODE_NOT_AGENT = 40301
CODE_UNAVAILABLE = 50301
KINDS = ("image", "voice", "file", "video")
FIELDS = ("accessKeyId", "secretKey", "sessionToken", "expiration", "bucket", "region", "keyPrefix", "dnsPoint")
NOT_DEPLOYED = "HTTP 404：该环境没有 file/credentials 路由（assistant-gateway 未部署 sync-dm-im 754d2bf）"


def _path(client):
    return f"{client.prefix}/file/credentials"


def _raw(client, kind):
    """直接发请求，拿到响应头（Envelope 不带头）。返回 (http 状态, code, data, 响应头)，不打印 data。"""
    headers = dict(client.default_headers)
    headers["Content-Type"] = "application/json"
    resp = client.session.post(client.base_url + _path(client), json={"kind": kind}, headers=headers,
                               timeout=client.timeout)
    try:
        body = resp.json()
    except ValueError:
        body = {}
    return resp.status_code, body.get("code"), body.get("data"), resp.headers


@pytest.mark.parametrize("kind", ["", "album", "IMAGE", "VIDEO"])
def test_bad_kind_rejected(bi_client, kind):
    env_ = bi_client.post(_path(bi_client), json={"kind": kind})
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code == CODE_PARAM_INVALID, f"kind={kind!r} 应返回 {CODE_PARAM_INVALID}，实际 {env_!r}"


def test_without_auth_rejected(anon_client):
    env_ = anon_client.post(_path(anon_client), json={"kind": "image"}, auth=False)
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code != CS_OK, f"未登录应被拒绝，实际 code={env_.code}"


def test_non_agent_rejected_40301(non_agent_client):
    env_ = non_agent_client.post(_path(non_agent_client), json={"kind": "image"})
    assert env_.http_status != 404, f"{NOT_DEPLOYED}: {env_!r}"
    assert env_.code == CODE_NOT_AGENT, f"非客服取凭证应返回 {CODE_NOT_AGENT}，实际 code={env_.code} msg={env_.msg!r}"


@pytest.mark.parametrize("kind", KINDS)
def test_agent_gets_credentials(bi_client, kind):
    status, code, data, headers = _raw(bi_client, kind)
    assert status != 404, NOT_DEPLOYED
    if code == CODE_UNAVAILABLE:
        pytest.skip(f"{kind}：附件上传暂不可用（50301），该环境还没配 assistant-gateway 的 upload 段或 {kind} 桶，"
                    f"见 sync-dm-im 附件联调待办 O-1、O-2")
    assert code != CODE_NOT_AGENT, "bi_client 不是已绑定客服（40301），换客服账号的 BI_TOKEN 或 CS_ADMIN_ID"
    assert code == CS_OK, f"{kind}：取凭证失败 code={code}"
    assert isinstance(data, dict), f"{kind}：data 应为对象"

    missing = [k for k in FIELDS if not data.get(k)]
    assert not missing, f"{kind}：凭证缺字段 {missing}"
    exp = data["expiration"]
    now = int(time.time())
    assert isinstance(exp, int) and now - 60 < exp <= now + 3600 + 300, \
        f"{kind}：expiration 应为约 1 小时后的 unix 秒（实际比现在晚 {exp - now if isinstance(exp, int) else '?'} 秒）"
    assert data["keyPrefix"].endswith("/"), f"{kind}：keyPrefix 应以 / 结尾（{{root}}/{{identityId}}/）"
    assert "no-store" in (headers.get("Cache-Control") or ""), f"{kind}：响应头应有 Cache-Control: no-store"
