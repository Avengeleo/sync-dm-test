"""会员侧 /cs/v1 未登录必须返回 401（http-gateway 的 csAuthUserID 行为）。

会员接口是 protobuf，这里只发空 body，验证的是鉴权先于解析。
对应验收：2（H5 未登录提示的服务端兜底）、19、21（附件地址鉴权的入口）。
"""

import pytest
import requests

pytestmark = [pytest.mark.cs]

PATHS = ["/cs/v1/summary", "/cs/v1/msg/by_seq", "/cs/v1/mute", "/cs/v1/key"]


@pytest.mark.parametrize("path", PATHS)
def test_member_cs_unauthenticated_is_401(member_base_url, path):
    resp = requests.post(
        member_base_url + path,
        data=b"",
        headers={"Content-Type": "application/octet-stream"},
        timeout=15,
    )
    assert resp.status_code == 401, f"{path} 未登录应 401，实际 {resp.status_code}"
