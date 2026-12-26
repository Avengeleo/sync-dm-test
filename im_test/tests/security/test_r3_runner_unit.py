"""r3 执行器：只传指定配置、两份许可缺一不可、只跑所选套件、跳过不算通过。"""
import json
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

from im_test import run_security_r3 as r


def arguments(tmp_path, **change):
    path = tmp_path / "r3.env"
    path.write_text("IM_SECURITY_ENV=dev\nIM_SECURITY_DEPLOYMENT=6b0a3f1\nIM_SECURITY_TOKEN=file-secret\n"
                    "OPEN_SECURITY_PASSWORD=file-pass\nOTHER=ignored\nIM_SECURITY_ALLOW_DEVICE_KICK=1\n")
    values = dict(env_file=path, suite="all", case=None, deployment_version=None,
                  allow_test_writes=True, fixtures_confirmed=True, report_dir=tmp_path / "report")
    return Namespace(**{**values, **change})


def executor(tail="", count=None, returncode=0):
    calls = []

    def execute(command, cwd, env, check):
        calls.append((command, env))
        total = r.expected(command) if count is None else count
        xml = next(c.split("=", 1)[1] for c in command if c.startswith("--junitxml="))
        rows = "".join("<testcase name='c%d'>%s</testcase>" % (i, tail if i == 0 else "") for i in range(total))
        Path(xml).write_text("<testsuite>" + rows + "</testsuite>")
        return SimpleNamespace(returncode=returncode)

    return calls, execute


def test_child_environment_only_uses_the_given_file(tmp_path):
    calls, execute = executor()
    parent = {"PATH": "/bin", "IM_SECURITY_TOKEN": "wrong", "OPEN_SECURITY_PASSWORD": "wrong", "DM_TOKEN": "x",
              "BI_TOKEN": "x", "PYTEST_ADDOPTS": "x"}
    assert r.run(arguments(tmp_path), execute=execute, parent_env=parent) == 0
    env = calls[0][1]
    assert env["IM_SECURITY_TOKEN"] == "file-secret" and env["OPEN_SECURITY_PASSWORD"] == "file-pass"
    assert env["IM_SECURITY_P2_ALLOW_WRITE"] == env["IM_SECURITY_P2_FIXTURE_CONFIRMED"] == "1"
    assert env["IM_SECURITY_ISOLATED_CONFIG"] == "1" and env["PATH"] == "/bin"
    assert env["IM_SECURITY_ALLOW_DEVICE_KICK"] == "0"
    assert not {"OTHER", "DM_TOKEN", "BI_TOKEN", "PYTEST_ADDOPTS"} & set(env)
    report = (tmp_path / "report" / "summary.json").read_text()
    assert json.loads(report)["complete"] and "file-secret" not in report and "file-pass" not in report


@pytest.mark.parametrize("suite,case,count", (
    ("all", None, 37), ("im", None, 15), ("openapi", None, 8), ("identity", None, 14),
    ("identity", "call_token_agora", 2), ("identity", "channel_forged_edit", 1),
    ("im", "kick_other_uid", 2), ("im", "chat_cancel", 1), ("openapi", "login_lock", 1),
))
def test_selected_scope_is_exact(tmp_path, suite, case, count):
    calls, execute = executor()
    assert r.run(arguments(tmp_path, suite=suite, case=case), execute=execute, parent_env={}) == 0
    assert len(calls) == 1 and r.expected(calls[0][0]) == count


@pytest.mark.parametrize("tail,count,returncode,code", (
    ("<skipped/>", None, 0, 2), ("<failure/>", None, 1, 1), ("", 3, 0, 2), ("", 0, 5, 2),
))
def test_skips_failures_and_missing_cases_are_not_success(tmp_path, tail, count, returncode, code):
    _, execute = executor(tail, count, returncode)
    assert r.run(arguments(tmp_path), execute=execute, parent_env={}) == code


@pytest.mark.parametrize("change", (
    {"allow_test_writes": False}, {"fixtures_confirmed": False}, {"case": "chat_cancel"},
    {"suite": "im", "case": "login_lock"}, {"env_file": "/not/exist"}, {"deployment_version": "latest"},
))
def test_bad_arguments_stop_before_running(tmp_path, change):
    with pytest.raises(r.SecurityRunError):
        r.run(arguments(tmp_path, **change), execute=lambda *a, **k: pytest.fail("不应启动"), parent_env={})


def test_existing_report_is_never_overwritten(tmp_path):
    (tmp_path / "report").mkdir()
    with pytest.raises(r.SecurityRunError):
        r.run(arguments(tmp_path), execute=lambda *a, **k: pytest.fail("不应启动"), parent_env={})


def test_live_entries_skip_without_configuration(monkeypatch):
    from im_test.tests.security import test_r3_im, test_r3_openapi
    from im_test import security_r3_openapi
    from im_test.security_p2_config import load_p2_config
    monkeypatch.setattr(test_r3_im, "load_p2_config", lambda: load_p2_config({}))
    empty = security_r3_openapi.load_config({})
    monkeypatch.setattr(test_r3_openapi, "load_config", lambda: empty)
    request = SimpleNamespace(node=SimpleNamespace(user_properties=[]))
    with pytest.raises(pytest.skip.Exception):
        test_r3_im.test_im("chat_cancel", "v1", request)
    with pytest.raises(pytest.skip.Exception):
        test_r3_im.test_identity("read_sync_call", "v1", request)
    with pytest.raises(pytest.skip.Exception):
        test_r3_openapi.test_openapi("app_read", request)
