"""读 assistant-srv 的 /metrics（2026-12-09 补；test_14、test_16 和 scripts/load_assign.py 共用）。

CS_METRICS_URL：assistant-srv 的 /metrics 地址（PROMETHEUS_PORT 指定的端口），多个实例用逗号分隔。
计数器、直方图按实例求和；assistant_sessions_pending 每个实例报的是同一个全局值，取最大。
只解析 Prometheus 文本格式里本测试用得到的部分（样本行），不依赖 prometheus_client。

2026-12-09 补：Pod 地址在集群外访问不到时，CS_METRICS_URL 也可以填 Prometheus 的地址：
- `/federate?match[]={job="dev/im-assistant-srv"}`：文本格式，同上解析；
- `/api/v1/query?query={job="dev/im-assistant-srv",__name__=~"assistant_.*"}`：JSON，按即时向量解析。
经过 Prometheus 时样本会多出 job、namespace、pod、instance 等抓取标签（核对业务标签时用 own_labels 去掉），
数据也会晚一个抓取周期，核对计数增量用 wait_delta 等。
"""

import json
import os
import re
import time

import requests

from cs_test.settings import env

_SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{([^}]*)\})?\s+(\S+)')
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def metrics_urls():
    # 只在逗号后面紧跟 http(s):// 时才切，Prometheus 查询地址的标签选择器里也有逗号
    return [u.strip() for u in re.split(r",\s*(?=https?://)", env("CS_METRICS_URL")) if u.strip()]


def parse(text):
    """返回 [(name, labels_dict, value)]，跳过注释和解析不了的行。"""
    out = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = _SAMPLE.match(line)
        if not m:
            continue
        try:
            value = float(m.group(4))
        except ValueError:
            continue
        labels = dict(_LABEL.findall(m.group(3) or ""))
        out.append((m.group(1), labels, value))
    return out


def parse_query_api(body):
    """Prometheus /api/v1/query 的即时向量结果转成 [(name, labels_dict, value)]。"""
    if body.get("status") != "success" or (body.get("data") or {}).get("resultType") != "vector":
        raise ValueError(f"Prometheus 查询没有返回即时向量：status={body.get('status')} error={body.get('error')}")
    out = []
    for r in body["data"].get("result") or []:
        labels = dict(r.get("metric") or {})
        name = labels.pop("__name__", "")
        try:
            out.append((name, labels, float(r["value"][1])))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return out


def scrape(urls=None, timeout=5):
    """抓所有实例，返回 {url: samples}。抓不到的实例抛异常（地址配错要早发现）。"""
    out = {}
    for url in urls or metrics_urls():
        r = requests.get(url, timeout=timeout)
        r.raise_for_status()
        if "/api/v1/" in url:
            out[url] = parse_query_api(r.json())
        else:
            out[url] = parse(r.text)
    return out


def total(scraped, name, **labels):
    """所有实例上 name 且标签匹配的样本求和（计数器、直方图的 _count/_sum）。没有样本返回 0。"""
    s = 0.0
    for samples in scraped.values():
        for n, ls, v in samples:
            if n == name and all(ls.get(k) == want for k, want in labels.items()):
                s += v
    return s


def gauge_max(scraped, name):
    """各实例上同名 gauge 的最大值；一个样本都没有返回 None。"""
    vals = [v for samples in scraped.values() for n, _, v in samples if n == name]
    return max(vals) if vals else None


def has(scraped, name):
    return any(n == name for samples in scraped.values() for n, _, _ in samples)


# Prometheus 抓取时加上的目标标签（kube-prometheus 的 ServiceMonitor 常见的这几个），不是 assistant-srv 自己打的
SCRAPE_LABELS = frozenset({"job", "instance", "namespace", "pod", "container", "endpoint", "service",
                           "cluster", "prometheus", "prometheus_replica"})


def own_labels(labels):
    """去掉 Prometheus 抓取标签后剩下的业务标签。直接读 Pod 的 /metrics 时原样返回。"""
    return {k: v for k, v in labels.items() if k not in SCRAPE_LABELS}


def via_prometheus(urls=None):
    """CS_METRICS_URL 是不是经过 Prometheus（federate 或查询 API），而不是 Pod 自己的 /metrics。"""
    return any("/federate" in u or "/api/v1/" in u for u in (urls or metrics_urls()))


def lag_sec(urls=None):
    """读到新值最多要等多久：CS_METRICS_LAG_SEC 优先；经过 Prometheus 默认 90 秒（抓取周期加余量），直读 Pod 为 0。"""
    v = os.environ.get("CS_METRICS_LAG_SEC", "").strip()
    if v:
        return float(v)
    return 90.0 if via_prometheus(urls) else 0.0


def wait_delta(before, name, want, timeout=None, interval=5, **labels):
    """反复抓取，直到 name（按标签匹配、所有实例求和）比 before 至少多 want，或者超过 timeout（默认 lag_sec()）。
    返回 (delta, 最后一次抓取结果)。直读 Pod 时只抓一次。"""
    deadline = time.time() + (lag_sec() if timeout is None else timeout)
    while True:
        now = scrape()
        delta = total(now, name, **labels) - total(before, name, **labels)
        if delta >= want or time.time() >= deadline:
            return delta, now
        time.sleep(interval)
