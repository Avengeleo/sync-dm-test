"""私人助理自测的环境变量读取，供 conftest 和各测试文件共用。"""

import os


def env(name, default=""):
    return os.environ.get(name, default).strip()


def repo(name, default):
    """本地仓库路径：环境变量优先，缺省用工作区下的默认目录。"""
    return env(name) or default


def first_env(*names):
    """按顺序取第一个非空的环境变量。值以 # 开头视为没填（和 im_test 的 .env 写法一致）。"""
    for name in names:
        value = env(name)
        if value and not value.startswith("#"):
            return value
    return ""


def member_http():
    """会员 http-gateway 地址和登录态：CS_MEMBER_* 优先，没配时复用 im_test 的 IM_* 配置。

    两边鉴权头格式相同（Authorization: token:userId），IM_TOKEN 就是同一个会员登录 token。
    返回 (base_url, token, user_id)，缺的项为空串。
    """
    return (
        first_env("CS_MEMBER_HTTP_BASE_URL", "IM_HTTP_BASE_URL"),
        first_env("CS_MEMBER_TOKEN", "IM_TOKEN"),
        first_env("CS_MEMBER_USER_ID", "IM_USER_ID"),
    )


def member_ws_url():
    """会员长连接地址（im-gateway WS）：CS_MEMBER_WS_URL 优先，没配时用 IM_WS_URL。"""
    return first_env("CS_MEMBER_WS_URL", "IM_WS_URL")
