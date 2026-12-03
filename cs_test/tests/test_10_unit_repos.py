"""单元自测入口：调用各仓库已有的单元测试。

默认不跑（耗时、依赖本地工具链）。运行方式：
    set CS_RUN_UNIT=1
    pytest -m cs_unit

覆盖范围（与 CASES.md 中的“单元”列对应）：
- sync-dm-im：crypto-srv 统一 TEA 转换、http-gateway /cs/v1、assistant-gateway BI 与 WS、
  assistant-srv 的 cryptoclient 与 conf、assistant-job 超时扫描、im-common 版本门槛、
  im-gateway 私人助理上行与下发；配置了 CS_TEST_MONGO_URI / CS_TEST_REDIS_ADDR 时再跑 biz、store
  （assistant-srv/biz 的 acceptance_test.go 按验收 3、7～11、13、14 逐条写好，需要 Mongo 副本集和 Redis）
- assistant-job 的 Mongo 用例在没配 CS_TEST_MONGO_URI 时由 go test 自己跳过，其余照常跑
- sync-bi-web：csCenter（mapping、csCenter）与 CsConsole（连接层、消息、httpService、logic）的 node --test
- sync-bi-api：admin/handler/cs_proxy（需要本地检出含该目录的分支，否则 skip）
"""

import glob
import os
import shutil
import subprocess

import pytest

from cs_test.settings import env, repo

pytestmark = [pytest.mark.cs, pytest.mark.cs_unit]

# 缺省取 sync-dm-test 的同级目录（各仓库并排检出），Windows 和 macOS 都适用
_WORKSPACE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
IM_REPO = repo("CS_IM_REPO", os.path.join(_WORKSPACE, "sync-dm-im"))
BI_WEB_REPO = repo("CS_BI_WEB_REPO", os.path.join(_WORKSPACE, "sync-bi-web"))
BI_API_REPO = repo("CS_BI_API_REPO", os.path.join(_WORKSPACE, "sync-bi-api"))
NODE_BIN = env("CS_NODE_BIN") or shutil.which("node") or "node"

# sync-dm-im 每个服务是独立 module，要在服务目录里执行 go test。
# (服务目录, 包模式)
GO_IM_PKGS = [
    ("crypto-srv", "./handler/..."),
    ("http-gateway", "./handler/..."),
    ("assistant-gateway", "./handler/..."),
    ("assistant-srv", "./cryptoclient/..."),
    ("assistant-srv", "./conf/..."),
    ("assistant-job", "./job/..."),           # 超时扫描、补分配；Mongo 用例没配环境变量时自己跳过
    ("im-common", "./gate/..."),              # 下行门槛：超签和通配 2.31.0、上架 1.5.6
    ("im-gateway", "./handler/im/..."),       # 会员上行 0x7001/0x7003/0x7005/0x7007 解析和回包
    ("im-gateway", "./handler/mq/..."),       # 下行 0x7002/0x7004/0x7006/0x7008 门控和转发
]
GO_IM_DB_PKGS = [
    ("assistant-srv", "./biz/..."),
    ("assistant-srv", "./store/..."),
]


@pytest.fixture(autouse=True)
def _unit_gate():
    if env("CS_RUN_UNIT") != "1":
        pytest.skip("单元自测默认不跑，设置 CS_RUN_UNIT=1 后再跑")


def _go_bin():
    go = shutil.which("go")
    if not go:
        pytest.skip("本机没有 go 命令")
    return go


def _go_test(svc_dir, pkg):
    """go test -mod=mod 可能改写 go.mod / go.sum（依赖缺失时补全），运行后必须还原。

    备份在运行前读取，finally 里原样写回，保证仓库里的 go.mod / go.sum 不被本测试改动。
    """
    names = ("go.mod", "go.sum")
    backup = {}
    for name in names:
        p = os.path.join(svc_dir, name)
        if os.path.isfile(p):
            with open(p, "rb") as f:
                backup[name] = f.read()
    try:
        return _run([_go_bin(), "test", "-mod=mod", "-count=1", pkg], svc_dir)
    finally:
        for name in names:
            p = os.path.join(svc_dir, name)
            if name in backup:
                with open(p, "wb") as f:
                    f.write(backup[name])


def _run(cmd, cwd):
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1200,
    )


def _assert_ok(proc, label):
    if proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-40:])
        pytest.fail(f"{label} 失败 (exit {proc.returncode})\n{tail}")


@pytest.mark.parametrize("svc,pkg", GO_IM_PKGS, ids=lambda v: v)
def test_go_im_unit(svc, pkg):
    svc_dir = os.path.join(IM_REPO, svc)
    if not os.path.isdir(svc_dir):
        pytest.skip(f"CS_IM_REPO 下没有 {svc}: {IM_REPO}")
    proc = _go_test(svc_dir, pkg)
    _assert_ok(proc, f"go test {svc} {pkg}")


@pytest.mark.parametrize("svc,pkg", GO_IM_DB_PKGS, ids=lambda v: v)
def test_go_im_db_unit(svc, pkg):
    """biz、store 需要真实 Mongo 和 Redis，没配则跳过。"""
    if not env("CS_TEST_MONGO_URI") or not env("CS_TEST_REDIS_ADDR"):
        pytest.skip("未配置 CS_TEST_MONGO_URI / CS_TEST_REDIS_ADDR")
    svc_dir = os.path.join(IM_REPO, svc)
    if not os.path.isdir(svc_dir):
        pytest.skip(f"CS_IM_REPO 下没有 {svc}: {IM_REPO}")
    proc = _go_test(svc_dir, pkg)
    _assert_ok(proc, f"go test {svc} {pkg}")


def test_go_bi_api_cs_proxy():
    if not os.path.isdir(os.path.join(BI_API_REPO, "admin", "handler", "cs_proxy")):
        pytest.skip(f"{BI_API_REPO} 当前分支没有 admin/handler/cs_proxy，请检出含该目录的分支")
    proc = _run([_go_bin(), "test", "-count=1", "./admin/handler/cs_proxy/..."], BI_API_REPO)
    _assert_ok(proc, "go test cs_proxy")


def _node_test_files():
    base = os.path.join(BI_WEB_REPO, "src")
    files = glob.glob(os.path.join(base, "views", "csCenter", "__tests__", "*.test.js"))
    files += glob.glob(os.path.join(base, "components", "CsConsole", "**", "__tests__", "*.test.js"), recursive=True)
    return sorted(files)


_NODE_FILES = _node_test_files()


@pytest.mark.parametrize("path", _NODE_FILES, ids=lambda p: os.path.relpath(p, BI_WEB_REPO))
def test_node_bi_web_unit(path):
    if not os.path.isdir(BI_WEB_REPO):
        pytest.skip(f"CS_BI_WEB_REPO 不存在: {BI_WEB_REPO}")
    proc = _run([NODE_BIN, "--test", path], BI_WEB_REPO)
    _assert_ok(proc, f"node --test {os.path.basename(path)}")
