"""一条命令跑完安全报告 r3 的 dev 补充自测。

退出码：0=所选全部通过，1=有失败，2=有跳过、缺配置或报告不完整。不自动重跑。
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

from dotenv import dotenv_values

from im_test.run_security_44_45 import SecurityRunError, _safe_deployment, summarize_junit
from im_test.security_r3 import CASES as IM_CASES
from im_test.security_r3_identity import CASES as IDENTITY_CASES
from im_test.security_r3_openapi import CASES as OPENAPI_CASES

ROOT = Path(__file__).resolve().parents[1]
NODES = {
    "im": [(case, "im_test/tests/security/test_r3_im.py::test_im[%s-%s]" % (case, version)) for case, version in IM_CASES],
    "openapi": [(case, "im_test/tests/security/test_r3_openapi.py::test_openapi[%s]" % case) for case in OPENAPI_CASES],
    "identity": [(case, "im_test/tests/security/test_r3_im.py::test_identity[%s-%s]" % (case, version))
                 for case, version in IDENTITY_CASES],
}


def expected(command):
    return sum("::" in part for part in command)


def child_environment(args, parent_env):
    if not Path(args.env_file).is_file():
        raise SecurityRunError("配置文件不存在")
    if not (args.allow_test_writes and args.fixtures_confirmed):
        raise SecurityRunError("需要同时指定 --allow-test-writes 和 --fixtures-confirmed")
    # 只用指定文件里的账号，避免误用本机其他环境变量或根目录 .env。
    child = {k: v for k, v in parent_env.items() if not k.startswith(("IM_", "DM_", "BI_", "OPEN_SECURITY_", "PYTEST_"))}
    child.update({k: v for k, v in dotenv_values(args.env_file, interpolate=False).items()
                  if k.startswith(("IM_", "OPEN_SECURITY_")) and v})
    if child.get("IM_SECURITY_ENV", "").strip().lower() != "dev":
        raise SecurityRunError("只在 dev 运行，配置文件里要写 IM_SECURITY_ENV=dev")
    child.update({
        "IM_SECURITY_DEPLOYMENT": _safe_deployment(args.deployment_version or child.get("IM_SECURITY_DEPLOYMENT", "")),
        "IM_SECURITY_P2_ALLOW_WRITE": "1", "IM_SECURITY_P2_FIXTURE_CONFIRMED": "1",
        "IM_SECURITY_CLIENT_TYPE": "2", "IM_SECURITY_ALLOW_DEVICE_KICK": "0",
        "IM_SECURITY_ISOLATED_CONFIG": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    })
    return child


def run(args, execute=subprocess.run, parent_env=None):
    suites = list(NODES) if args.suite == "all" else [args.suite]
    nodes = [node for suite in suites for case, node in NODES[suite] if args.case in (None, case)]
    if not nodes or (args.case and args.suite == "all"):
        raise SecurityRunError("--case 要和它所属的 --suite 一起指定")
    env = child_environment(args, os.environ if parent_env is None else parent_env)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report = Path(args.report_dir or ROOT / ".reports" / ("im-security-r3-%s-%s" % (stamp, uuid.uuid4().hex[:8]))).resolve()
    if report.exists():
        raise SecurityRunError("报告目录已存在，请换一个新目录")
    report.mkdir(parents=True)
    xml = report / "im-security-r3.xml"
    command = [sys.executable, "-m", "pytest", *nodes, "-v", "-rs", "--tb=short", "--no-showlocals",
               "-p", "no:cacheprovider", "-o", "junit_family=xunit1", "--junitxml=" + str(xml)]
    try:
        returncode = execute(command, cwd=ROOT, env=env, check=False).returncode
    except KeyboardInterrupt:
        returncode = 2
    result = summarize_junit(xml, returncode)
    result.update(suite=args.suite, case=args.case, deployment=env["IM_SECURITY_DEPLOYMENT"], expected_tests=len(nodes))
    result["complete"] = result["complete"] and result["tests"] == len(nodes)
    (report / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("r3 自测：通过%(passed)d 失败%(failed)d 错误%(errors)d 跳过%(skipped)d，应跑%(expected_tests)d" % result)
    print("报告目录：" + str(report))
    return 0 if result["complete"] else 1 if result["failed"] or result["errors"] else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--suite", choices=("all", *NODES), default="all")
    parser.add_argument("--case")
    parser.add_argument("--deployment-version")
    parser.add_argument("--report-dir")
    parser.add_argument("--allow-test-writes", action="store_true")
    parser.add_argument("--fixtures-confirmed", action="store_true")
    try:
        return run(parser.parse_args(argv))
    except SecurityRunError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
