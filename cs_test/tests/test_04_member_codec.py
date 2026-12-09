"""会员侧 protobuf 编解码的离线自测（不需要任何服务）。

参考向量由本机 protoc 3.x（protoc-29.3）对 assistant_client.proto 执行
    protoc --encode=go.micro.srv.im.assistantsrv.<Msg> -I <dir> assistant_client.proto
生成，这里把字节固化下来。编码结果必须逐字节一致，解码结果必须一致。

对应验收：19、20（库内只有密文：CsCipher 的字段结构）、6（历史按 seq 连续：CsMsgBySeq 字段）。
"""

import pytest

from cs_test.member_codec import CS_DIRECTION, CS_MSG_TYPE, CS_SENDER_TYPE, decode, encode

pytestmark = [pytest.mark.cs]

SUMMARY_RESP_VALUES = {
    "unread": 3,
    "readSeq": 12,
    "lastMsg": {
        "msgId": "m1",
        "seq": 12,
        "senderType": CS_SENDER_TYPE["CS_SENDER_ASSISTANT"],
        "msgType": CS_MSG_TYPE["CS_TEXT_MSG"],
        "cipher": {"keyVersion": "tea1", "secretKey": b"\x01\x02", "cipherData": b"\x03\x04\x05"},
        "serverTime": 1700000000,
        "clientMsgId": "c1",
        "clientType": 2,
    },
    "names": {"zh-CN": "客服"},
    "iconUrl": "https://x/y.png",
    "profileVer": 3,
    "mute": True,
}

# (消息名, 输入字段, protoc 参考字节的十六进制)
VECTORS = [
    (
        "CsSummaryReq",
        {"clientType": 2, "userId": 1001},
        "0802A006E907",
    ),
    (
        "CsSummaryResp",
        SUMMARY_RESP_VALUES,
        "1803200C2A270A026D31100C180220012A0F0A0474656131120201021A030304054080E2CFAA064A0263315002320F0A057A682D434E1206E5AEA2E69C8D3A0F68747470733A2F2F782F792E706E6740034801",
    ),
    (
        "CsMsgBySeqReq",
        {"direction": CS_DIRECTION["CS_DIRECTION_OLDER"], "baseSeq": 50, "count": 30, "clientType": 2, "userId": 1001},
        "08011032181E2002A006E907",
    ),
    (
        "CsMsgBySeqResp",
        {
            "msgs": [{"msgId": "m2", "seq": 49, "senderType": 1, "msgType": 2, "clientType": 2}],
            "maxSeq": 60,
            "minSeq": 1,
            "nextSeq": 31,
            "hasMore": True,
        },
        "1A0C0A026D321031180120025002203C2801301F3801",
    ),
    (
        "CsMuteReq",
        {"mute": True, "clientType": 2, "userId": 1001},
        "08011002A006E907",
    ),
    (
        "CsReadReq",
        {"readSeq": 99, "clientType": 0, "userId": 1001},
        "0863A006E907",
    ),
]


@pytest.mark.parametrize("msg,values,hexbytes", VECTORS, ids=[v[0] for v in VECTORS])
def test_encode_matches_protoc_bytes(msg, values, hexbytes):
    assert encode(msg, values).hex().upper() == hexbytes


def _is_subset(expected, actual):
    """期望里写出的字段都要匹配；解码器补的默认值字段不参与比较。"""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(_is_subset(v, actual.get(k)) for k, v in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(
            _is_subset(e, a) for e, a in zip(expected, actual))
    return expected == actual


@pytest.mark.parametrize("msg,values,hexbytes", VECTORS, ids=[v[0] for v in VECTORS])
def test_decode_protoc_bytes_roundtrip(msg, values, hexbytes):
    decoded = decode(msg, bytes.fromhex(hexbytes))
    assert _is_subset(values, decoded), f"{msg} 解码结果与期望不一致: {decoded!r}"


def test_summary_resp_cipher_is_opaque_bytes():
    """库内和线上只有密文：CsCipher 三个字段都原样返回，不做任何解析。"""
    decoded = decode("CsSummaryResp", bytes.fromhex(VECTORS[1][2]))
    cipher = decoded["lastMsg"]["cipher"]
    assert cipher["keyVersion"] == "tea1"
    assert cipher["secretKey"] == b"\x01\x02"
    assert cipher["cipherData"] == b"\x03\x04\x05"


def test_negative_int32_roundtrip():
    """code 是 int32，负数要按 64 位补码编码，解码要还原成负数。"""
    body = encode("CsMuteResp", {"code": -1, "msg": "x", "mute": True})
    assert decode("CsMuteResp", body)["code"] == -1


def test_unknown_field_is_skipped():
    """服务端新增字段时老客户端要忽略，不能报错。"""
    body = bytes.fromhex("08011002A006E907") + bytes([(15 << 3) | 0, 0x2A])  # 未知字段 15，varint
    decoded = decode("CsMuteReq", body)
    assert decoded["mute"] is True and decoded["userId"] == 1001


def test_empty_body_gives_defaults():
    decoded = decode("CsSummaryResp", b"")
    assert decoded["code"] == 0 and decoded["unread"] == 0 and decoded["lastMsg"] is None
    assert decoded["names"] == {} and decoded["mute"] is False


def test_truncated_body_raises():
    # 字段 5（lastMsg，长度分隔）声明长度 16，实际只有 1 字节
    with pytest.raises(ValueError):
        decode("CsSummaryResp", bytes.fromhex("2A10" + "0A"))


# ── 2026-12-09 补：客服已读回执（sync-dm-im c4924d7）──
# 参考字节由本机 protoc 33.2 对 sync-dm-im/im-common/proto 下的 .proto 执行 --encode 得到：
#   protoc -I app -I assistantsrv --encode=go.micro.srv.im.app.CsPeerReadDeliver app/im.cs.proto
#   protoc -I assistantsrv --encode=go.micro.srv.im.assistantsrv.CsSummaryResp assistantsrv/assistant_client.proto
PEER_READ_VECTORS = [
    ("CsPeerReadDeliver", {"readSeq": 300}, "08ac02"),
    ("CsSummaryResp", {"mute": True, "peerReadSeq": 5}, "48015005"),
    ("CsSummaryResp", {"peerReadSeq": 1234567890123}, "50cb89ec8ff723"),
]


@pytest.mark.parametrize("msg,values,hexbytes", PEER_READ_VECTORS)
def test_peer_read_fields_match_protoc(msg, values, hexbytes):
    assert encode(msg, values).hex() == hexbytes
    decoded = decode(msg, bytes.fromhex(hexbytes))
    for k, v in values.items():
        assert decoded[k] == v, f"{msg}.{k}: {decoded[k]!r} != {v!r}"


def test_summary_without_peer_read_seq_is_zero():
    """没部署 c4924d7 的服务端不带第 10 个字段，解出来是 0（test_07 据此提示未部署）。"""
    assert decode("CsSummaryResp", bytes.fromhex("4801"))["peerReadSeq"] == 0
