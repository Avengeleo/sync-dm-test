"""安全报告 r3 真实 dev 自测（dm-im），通过 python -m im_test.run_security_r3 运行。"""
import pytest

from im_test import security_r3_identity as identity
from im_test.security_p2_config import P2Blocked, load_p2_config
from im_test.security_r3 import CASES, FAILURES, run_case


def _run(run_case, case, version, request):
    config = load_p2_config()
    request.node.user_properties.append(("deployment", config["deployment"]))
    try:
        run_case(config, case, version, record=lambda *item: request.node.user_properties.append(item))
    except P2Blocked as exc:
        pytest.skip(str(exc))
    except FAILURES as exc:
        pytest.fail(str(exc), pytrace=False)
    except Exception as exc:  # 原始异常可能带凭证，只报类型
        pytest.fail("未分类异常 " + type(exc).__name__, pytrace=False)


@pytest.mark.write
@pytest.mark.parametrize("case,version", CASES)
def test_im(case, version, request):
    _run(run_case, case, version, request)


@pytest.mark.write
@pytest.mark.parametrize("case,version", identity.CASES)
def test_identity(case, version, request):
    _run(identity.run_case, case, version, request)
