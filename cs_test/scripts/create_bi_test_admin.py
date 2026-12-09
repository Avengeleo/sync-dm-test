"""在 dev 的 BI 后台创建一个「绑定测试用」管理员账号（没有角色、不登录，只为客服绑定/解绑测试用）。

用法（工作区根 .env 里要有 BI_BASE_URL、BI_TOKEN，BI_TOKEN 为超级管理员的登录 token）：
    .venv\\Scripts\\python.exe cs_test\\scripts\\create_bi_test_admin.py <手机号>

手机号必填。dev 服务端返回 code 50023（“手机号和谷歌验证器至少绑定一个”）时，说明服务端还有额外校验，本脚本只会报错、不会写库。
只打印新账号的 ID 和名称，不打印密码。密码是随机生成的，用完即弃；账号不会被用来登录。
"""

import os
import secrets
import sys
import uuid

import requests
from dotenv import load_dotenv

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
load_dotenv(os.path.join(ROOT, ".env"))

BASE = (os.environ.get("BI_BASE_URL") or os.environ.get("CS_BI_BASE_URL") or "").rstrip("/")
TOKEN = os.environ.get("BI_TOKEN", "").strip()
# BI 后台管理员接口：bi-api admin/handler/admin 的 /admin/admin/*（前端 /admin/add、/admin/list 同理）
ADD = "/admin/admin/add"
LIST = "/admin/admin/list"


def _post(path, body):
    r = requests.post(BASE + path, json=body, headers={"X-Chat-admin": TOKEN}, timeout=15)
    try:
        data = r.json()
    except ValueError:
        sys.exit(f"{path}: 非 JSON 响应 HTTP {r.status_code}")
    return data


def main():
    if not BASE or not TOKEN:
        sys.exit("需要 BI_BASE_URL 和 BI_TOKEN（超级管理员 token）")
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        sys.exit("用法: create_bi_test_admin.py <手机号>")
    mobile = sys.argv[1].strip()
    tag = uuid.uuid4().hex[:8]
    name = f"cs-selftest-bind-{tag}"
    body = {
        "name": name,
        "mobile": mobile,
        "password": secrets.token_urlsafe(16),  # 随机密码，不保存
        "status": 1,
        "role_id": 0,  # 没有任何角色（客服绑定要求账号没有客服角色）
    }
    res = _post(ADD, body)
    if res.get("code") != 200:
        sys.exit(f"创建失败: {res!r}")

    listed = _post(LIST, {"page": 1, "size": 50, "name": name})
    rows = (listed.get("data") or {}).get("list") or (listed.get("data") or {}).get("data") or []
    match = [r for r in rows if r.get("name") == name]
    if not match:
        sys.exit(f"已提交创建，但列表里没找到 {name}，请到 BI 后台核对。原始列表: {listed!r}")
    print(f"BI 测试账号已创建：id={match[0].get('id')} name={name}")


if __name__ == "__main__":
    main()
