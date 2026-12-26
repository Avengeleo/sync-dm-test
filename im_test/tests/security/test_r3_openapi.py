"""安全报告 r3 真实 dev 自测（open-api），通过 python -m im_test.run_security_r3 运行。"""
import pytest

from im_test.security_p2_config import P2Blocked, P2Error
from im_test.security_r3_openapi import CASES, load_config, run_case


@pytest.mark.write
@pytest.mark.parametrize("case", CASES)
def test_openapi(case, request):
    config = load_config()
    request.node.user_properties.append(("deployment", config["deployment"]))
    try:
        run_case(config, case)
    except P2Blocked as exc:
        pytest.skip(str(exc))
    except P2Error as exc:
        pytest.fail(str(exc), pytrace=False)
    except Exception as exc:  # 原始异常可能带凭证，只报类型
        pytest.fail("未分类异常 " + type(exc).__name__, pytrace=False)
