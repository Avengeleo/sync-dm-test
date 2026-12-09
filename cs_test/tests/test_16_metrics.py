"""assistant-srv 的接待监控指标（任务 S-11，sync-dm-im `46312ca`；只读）。2026-12-09 补。

核对新加的三个指标在 /metrics 上能看到，待接入数和工作台的待接入列表一致：
- assistant_sessions_pending：待接入数，抓取时现查库，各实例报同一个全局值
- assistant_assign_wait_seconds：等待接入时长（直方图，进程启动就有，样本数从 0 开始）
- assistant_session_end_total{reason,from}：结束次数，第一次有接待结束后才出现

需要：CS_METRICS_URL（assistant-srv 的 /metrics 地址，PROMETHEUS_PORT 指定的端口；多个实例逗号分隔。
Pod 访问不到时可以填 Prometheus 的 federate 或查询 API 地址，见 metrics_scrape.py）。
待接入数的比对还要客服配置（同 test_02）。等待时长和结束次数的增量分别由 test_15、test_14 在写数据时核对。
"""

import pytest

from cs_test.flow_helpers import ok
from cs_test.metrics_scrape import gauge_max, has, metrics_urls, own_labels, scrape

pytestmark = pytest.mark.skipif(not metrics_urls(), reason="未配置 CS_METRICS_URL（assistant-srv 的 /metrics 地址）")


@pytest.fixture(scope="module")
def scraped():
    try:
        return scrape()
    except Exception as e:
        pytest.fail(f"抓不到 /metrics：{e}。检查 assistant-srv 是否设置了 PROMETHEUS_PORT、CS_METRICS_URL 是否可达")


def test_new_metrics_exposed(scraped):
    for url, samples in scraped.items():
        names = {n for n, _, _ in samples}
        assert "assistant_sessions_pending" in names, (
            f"{url} 没有 assistant_sessions_pending：这个实例还没部署 46312ca，或者查库失败（看 assistant-srv 日志的 "
            f"「metrics: count pending sessions」）")
        assert "assistant_assign_wait_seconds_count" in names, f"{url} 没有 assistant_assign_wait_seconds：还没部署 46312ca"


def test_pending_gauge_values_agree(scraped):
    """各实例查的是同一个库，值应该一样（抓取有先后，允许差 1）。"""
    vals = [v for samples in scraped.values() for n, _, v in samples if n == "assistant_sessions_pending"]
    assert vals and all(v >= 0 for v in vals), f"待接入数异常：{vals}"
    assert max(vals) - min(vals) <= 1, f"各实例报的待接入数不一致：{vals}"


def test_pending_gauge_matches_workbench(bi_client):
    """和工作台待接入列表的条数一致。两次读取之间可能有人进线，重试几次。"""
    last = None
    for _ in range(3):
        before = len(ok(bi_client.pending(), "待接入列表")["sessions"])
        gauge = gauge_max(scrape(), "assistant_sessions_pending")
        after = len(ok(bi_client.pending(), "待接入列表")["sessions"])
        if gauge is not None and before == after == int(gauge):
            return
        last = (before, gauge, after)
    pytest.fail(f"待接入数和工作台对不上（列表前、指标、列表后）：{last}。"
                "工作台的待接入列表有分页上限时，条数多于一页会对不上")


def test_session_end_counter_labels(scraped):
    """结束次数只有 reason、from 两个标签（不能带用户、会话 ID），取值在约定范围内（还没有接待结束过时没有样本，跳过）。
    经过 Prometheus 读时会多出 job、pod 等抓取标签，先去掉再比（2026-12-09 dev 用 Prometheus 地址跑时误报过）。"""
    if not has(scraped, "assistant_session_end_total"):
        pytest.skip("还没有接待结束过，assistant_session_end_total 没有样本")
    for samples in scraped.values():
        for n, labels, _ in samples:
            if n != "assistant_session_end_total":
                continue
            mine = own_labels(labels)
            assert set(mine) == {"reason", "from"}, (
                f"去掉抓取标签后业务标签多了或少了：{mine}（原始标签 {labels}）。"
                "多出的如果是 Prometheus 加的目标标签，补进 metrics_scrape.SCRAPE_LABELS")
            assert mine["reason"] in ("agent", "timeout") and mine["from"] in ("serving", "pending"), mine
