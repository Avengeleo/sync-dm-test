"""限时消息:到期后查不到。

最短时长是 24 小时,所以分两天:第一天跑 test_31 会把消息记到 im_test/.ttl_pending.json,
24 小时后再跑本文件。没有到期的消息时跳过。
需先在 dev 执行 sync-dm-im/docs/限时消息/ttl-indexes.js,再用同目录的 check-ttl-indexes.js 核对。
没有索引时读接口也会过滤掉到期消息,本用例照样通过,但库里不会真的删。
"""

import time

import pytest

from im_test.ttl_conv import load_pending, save_pending

GRACE_MS = 5 * 60 * 1000  # TTL 监视器每分钟扫一次,多留几分钟


def test_expired_messages_gone(offline_http_peer):
    rows = [r for r in load_pending() if r["owner"] == offline_http_peer.user_id]
    if not rows:
        pytest.skip("没有待验证的消息,先跑 test_31")
    now = int(time.time() * 1000)
    due = [r for r in rows if r["expire_at"] + GRACE_MS < now]
    if not due:
        left = min(r["expire_at"] for r in rows) + GRACE_MS - now
        pytest.skip(f"还没到期,最早一条还要 {left / 3600000:.1f} 小时")

    alive = [r for r in due if offline_http_peer.ttl_by_id(r["kind"], r["conv_id"], r["msg_id"])]
    assert not alive, f"已到期但还能查到:{alive}"
    save_pending([r for r in load_pending() if r not in due])
    print(f"\n[ttl] {len(due)} 条已到期消息都查不到了")
