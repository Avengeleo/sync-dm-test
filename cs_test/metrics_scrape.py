"""读 assistant-srv 的 /metrics（2026-12-09 补；test_14、test_16 和 scripts/load_assign.py 共用）。

CS_METRICS_URL：assistant-srv 的 /metrics 地址（PROMETHEUS_PORT 指定的端口），多个实例用逗号分隔。
计数器、直方图按实例求和；assistant_sessions_pending 每个实例报的是同一个全局值，取最大。
只解析 Prometheus 文本格式里本测试用得到的部分（样本行），不依赖 prometheus_client。
"""

import re

import requests

from cs_test.settings import env

_SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{([^}]*)\})?\s+(\S+)')
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def metrics_urls():
    return [u.strip() for u in env("CS_METRICS_URL").split(",") if u.strip()]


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


def scrape(urls=None, timeout=5):
    """抓所有实例，返回 {url: samples}。抓不到的实例抛异常（地址配错要早发现）。"""
    out = {}
    for url in urls or metrics_urls():
        r = requests.get(url, timeout=timeout)
        r.raise_for_status()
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
