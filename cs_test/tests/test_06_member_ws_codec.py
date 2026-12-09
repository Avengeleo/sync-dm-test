"""会员长连接帧体和上行密文的离线自测（不需要任何服务）。

参考向量来源：
- 帧体：protoc 33.2 对 sync-dm-im develop 的 im.cs.proto、im.msg.proto（-I app -I assistantsrv）执行
  protoc --encode=go.micro.srv.im.app.<Msg>（MESChatDeliveredAck 为 im.app.ptl.MESChatDeliveredAck）；
  BContent、BMessage 来自 dm-common/utils/tea_encrypt/tea_proto/tea.proto（无 package）。
- TEA：dm-common 的 TeaEncryptBytes（16 轮）对 key=00..0f、明文=00..14（21 字节，末尾 5 字节不足一块）的输出。
- 整条上行密文链路已用 crypto-srv 的 decryptHybridBContentNoLog 交叉验证过一次（Python 加密、Go 解开、
  去补齐后解出 BMessage），这里用同样的步骤在 Python 里还原，防止以后改坏。

对应验收：4、5（四种消息收发的上行格式）、19、20（会员密文只有私人助理私钥能解）。
"""

import base64

import pytest
import websocket

from cs_test.member_codec import CS_CHAT_MSG_TYPE, CS_MSG_TYPE, CS_SYS_CODE, decode, encode
from cs_test.member_crypto import (
    bi_reply_body,
    load_rsa_public_key,
    member_cipher,
    rsa_encrypt_pkcs1v15,
    tea_decrypt,
    tea_encrypt,
    pkcs7_pad,
    pkcs7_unpad,
    zero_pad,
    zero_unpad,
    text_bmessage,
)
from cs_test.member_ws import (
    CS_CHAT,
    CS_CHAT_ACK,
    CS_MSG_DELIVER,
    CS_MSG_DELIVER_ACK,
    CS_READ,
    CS_READ_ACK,
    CsWsClient,
)
from im_test import frame

pytestmark = [pytest.mark.cs]

NON_ERR = 0x8000

# (消息名, 字段, protoc 参考字节)
ENCODE_VECTORS = [
    (
        "CsChat",
        {
            "chat": {
                "sToId": 10000, "sFromId": 1001, "sMsgId": "c-1", "msgType": CS_CHAT_MSG_TYPE,
                "encrypt": 1, "sContent": b"\x0a\x02ab\x12\x03xyz", "encryptVersion": "v3",
            },
            "contentType": CS_MSG_TYPE["CS_TEXT_MSG"], "lang": "zh-CN", "clientVersion": "2.31.0",
        },
        # MESChat.msgType 已从 12 改为 1001（varint e9 07），外层长度 1e → 1f。没有 protoc，按字段号手工改，
        # test_ws_encode_matches_protoc 会用 Python 编码器和这里的字节比对，改错会失败
        "0a1f08904e10e9071a03632d3120e9073001" "3a090a026162120378797a5a02763310011a057a682d434e2206322e33312e30",
    ),
    ("CsRead", {"readSeq": 43}, "082b"),
    ("CsFocus", {"open": True}, "0801"),
    (
        "MESChatDeliveredAck",
        {"sFromId": 10000, "sToId": 1001, "sMsgId": "m-9", "msgTime": 1764750000123},
        "08904e10e9071a036d2d3920fbffaf9aae33",
    ),
    ("BContent", {"secretKey": b"\x01\x02\x03", "cipherData": b"\xff\x00"}, "0a030102031202ff00"),
    ("BMessage", {"contentType": 1, "content": "你好"}, "08011206e4bda0e5a5bd"),
]

# (消息名, protoc 参考字节, 期望解出的字段子集)
DECODE_VECTORS = [
    (
        "CsChatAck",
        "0a1308e9071203632d311880ffaf9aae3320808002102a",
        {"ack": {"sUserId": 1001, "sMsgId": "c-1", "sendtime": 1764750000000, "errcode": NON_ERR}, "seq": 42},
    ),
    (
        "CsMsgDeliver",
        # 同上：msgType 12 → 1001，外层长度 1e → 1f
        "0a1f08e90710904e1a036d2d3920e907" "28fbffaf9aae3330013a0201025a027631102b18022001280a",
        {
            "chat": {
                "sToId": 1001, "sFromId": 10000, "sMsgId": "m-9", "msgType": CS_CHAT_MSG_TYPE,
                "msgTime": 1764750000123, "encrypt": 1, "sContent": b"\x01\x02", "encryptVersion": "v1",
            },
            "seq": 43, "unread": 2,
            "sysCode": CS_SYS_CODE["CS_SYS_WELCOME"], "contentType": CS_MSG_TYPE["CS_SYSTEM_MSG"],
        },
    ),
    ("CsReadAck", "082b18808002", {"readSeq": 43, "unread": 0, "errcode": NON_ERR}),
    ("CsUnreadDeliver", "082b1001", {"readSeq": 43, "unread": 1}),
]

TEA_KEY = bytes(range(16))
TEA_PLAIN = bytes(range(21))
TEA_GO_OUTPUT = "5197dfca3f652f37f537a448ca18fa2f1011121314"  # dm-common TeaEncryptBytes 的输出

# 只给本文件用的一次性 1024 位测试密钥（openssl genrsa 生成），和任何环境无关
TEST_PUB_PKIX = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDM2AhY7RhH6kA92wMdGOj2SloG
gm1psYKbU1V0Oh3JfnwuR4moY3vaerIXf6B6gAEu67wmIjgSVJVWlClN7lACEWfH
/aVYxeFLzYcLIMj8HTTZWOvf5jNs4hjpkJJpUU0pZ4mVOnIPPJxgrchQuf+bBbeq
ZHwes0IwlE/SG4cJNwIDAQAB
-----END PUBLIC KEY-----"""
TEST_PUB_PKCS1 = """-----BEGIN RSA PUBLIC KEY-----
MIGJAoGBAMzYCFjtGEfqQD3bAx0Y6PZKWgaCbWmxgptTVXQ6Hcl+fC5Hiahje9p6
shd/oHqAAS7rvCYiOBJUlVaUKU3uUAIRZ8f9pVjF4UvNhwsgyPwdNNlY69/mM2zi
GOmQkmlRTSlniZU6cg88nGCtyFC5/5sFt6pkfB6zQjCUT9Ibhwk3AgMBAAE=
-----END RSA PUBLIC KEY-----"""
TEST_N = int(
    "ccd80858ed1847ea403ddb031d18e8f64a5a06826d69b1829b5355743a1dc97e7c2e4789a8637bda7ab2177fa07a8001"
    "2eebbc2622381254955694294dee50021167c7fda558c5e14bcd870b20c8fc1d34d958ebdfe6336ce218e990926951"
    "4d296789953a720f3c9c60adc850b9ff9b05b7aa647c1eb34230944fd21b870937", 16)
TEST_D = int(
    "afa5bee2a1cb643f157ef4c1a2bdad65233436c8b8111d4924ef3c2341823138e83ab6d4ef32ff0cc490d95d72ba17f0"
    "ebceefb2b33ce95ae6032b608f967dbafe159e01ee975ed88efccbbf98b8fa6cd884cd2ad3e91a119fcb33be28d77c"
    "8db7cd17dad7b100a2b609961efa2e615654783bf88e4b6db5bd74afcb0902a661", 16)


def _rsa_decrypt_pkcs1v15(cipher):
    """测试用：私钥解密并去掉 00 02 PS 00 填充。"""
    k = (TEST_N.bit_length() + 7) // 8
    em = pow(int.from_bytes(cipher, "big"), TEST_D, TEST_N).to_bytes(k, "big")
    assert em[:2] == b"\x00\x02", f"填充头不对: {em[:2].hex()}"
    sep = em.index(b"\x00", 2)
    assert sep >= 10, "PS 至少 8 个非零字节"
    return em[sep + 1:]


def _subset(actual, expected, path=""):
    for k, v in expected.items():
        if isinstance(v, dict):
            _subset(actual[k], v, f"{path}{k}.")
        else:
            assert actual[k] == v, f"{path}{k}: 实际 {actual[k]!r}，期望 {v!r}"


@pytest.mark.parametrize("name,values,hexstr", ENCODE_VECTORS, ids=[v[0] for v in ENCODE_VECTORS])
def test_ws_encode_matches_protoc(name, values, hexstr):
    assert encode(name, values).hex() == hexstr


@pytest.mark.parametrize("name,values,hexstr", ENCODE_VECTORS, ids=[v[0] for v in ENCODE_VECTORS])
def test_ws_encode_decode_round_trip(name, values, hexstr):
    _subset(decode(name, bytes.fromhex(hexstr)), values)


@pytest.mark.parametrize("name,hexstr,expected", DECODE_VECTORS, ids=[v[0] for v in DECODE_VECTORS])
def test_ws_decode_protoc_bytes(name, hexstr, expected):
    _subset(decode(name, bytes.fromhex(hexstr)), expected)


def test_tea_matches_go_implementation():
    """只加密完整的 8 字节块，末尾不足一块原样保留（和 TeaEncryptBytes 一致）。"""
    out = tea_encrypt(TEA_PLAIN, TEA_KEY)
    assert out.hex() == TEA_GO_OUTPUT
    assert out[16:] == TEA_PLAIN[16:], "不足一块的尾巴不加密"
    assert tea_decrypt(out, TEA_KEY) == TEA_PLAIN


@pytest.mark.parametrize("n,padded", [(0, 8), (1, 8), (7, 8), (8, 16), (9, 16), (16, 24)])
def test_pkcs7_pad_to_block(n, padded):
    """PKCS#7：整块时也补满一块，补齐字节的值等于补齐长度。"""
    out = pkcs7_pad(b"\x01" * n)
    assert len(out) == padded
    assert out[n:] == bytes([padded - n]) * (padded - n)
    assert pkcs7_unpad(out) == b"\x01" * n


@pytest.mark.parametrize("bad", [b"", b"\x01\x02\x03", b"\x01" * 7 + b"\x00", b"\x01" * 7 + b"\x09",
                                 b"\x01\x02\x03\x04\x05\x06\x02\x03"])
def test_pkcs7_unpad_rejects_bad_padding(bad):
    with pytest.raises(ValueError):
        pkcs7_unpad(bad)


def test_load_public_key_pkix_and_pkcs1():
    assert load_rsa_public_key(TEST_PUB_PKIX) == (TEST_N, 65537)
    assert load_rsa_public_key(TEST_PUB_PKCS1) == (TEST_N, 65537)


def test_rsa_pkcs1v15_round_trip():
    key = bytes(range(16))
    cipher = rsa_encrypt_pkcs1v15(key, TEST_N, 65537)
    assert len(cipher) == 128
    assert _rsa_decrypt_pkcs1v15(cipher) == key
    assert rsa_encrypt_pkcs1v15(key, TEST_N, 65537) != cipher, "每次填充随机，密文应不同"


@pytest.mark.parametrize("text", ["[cs-selftest] 你好", "1234567", "12345678", "x"])
def test_member_cipher_decrypts_like_crypto_srv(text):
    """按 crypto-srv CsToStored 的步骤解：RSA 解出 TEA 密钥 → TEA 解密 → 严格去 PKCS#7 补齐 → BMessage。"""
    bc = decode("BContent", member_cipher(text_bmessage(text), TEST_PUB_PKIX))
    tea_key = _rsa_decrypt_pkcs1v15(bc["secretKey"])
    assert len(tea_key) == 16
    assert len(bc["cipherData"]) % 8 == 0, "补齐后必须整块，否则末尾会明文直出"
    plain = zero_unpad(tea_decrypt(bc["cipherData"], tea_key))
    msg = decode("BMessage", plain)
    assert msg["contentType"] == 1 and msg["content"] == text


def test_bi_reply_body_is_base64_bmessage():
    msg = decode("BMessage", base64.b64decode(bi_reply_body("客服回复")))
    # decode 会带出 schema 里所有字段（附件字段取默认值），只比文字消息用到的两个，其余必须是默认值
    assert msg["contentType"] == 1 and msg["content"] == "客服回复"
    assert not msg["url"] and not msg["teaKey"] and not msg["logicType"]


# ── CsWsClient 的收发逻辑（假连接，不需要服务）──

class _FakeWs:
    """按顺序吐出预置的服务端帧，记录客户端发出的帧。"""

    def __init__(self, frames):
        self.frames = list(frames)
        self.sent = []

    def settimeout(self, _):
        pass

    def recv(self):
        if not self.frames:
            raise websocket.WebSocketTimeoutException("no more frames")
        return self.frames.pop(0)

    def send_binary(self, data):
        self.sent.append(data)

    def close(self):
        pass


def _ws_client(frames):
    c = CsWsClient("ws://fake", 1001, "tok", 2, timeout=0.3, app_version="2.31.0", key={
        "assistantUid": 10000, "assistantPublicKey": TEST_PUB_PKIX, "assistantKeyVer": "v7",
    })
    c.ws = _FakeWs(frames)
    return c


def test_ws_send_text_frame_and_buffering():
    """发第一条时欢迎语 0x7004 先于 ACK 到达：ACK 按 clientMsgId 匹配，欢迎语留在缓冲区里后面能取到。"""
    welcome = frame.build_frame(CS_MSG_DELIVER, encode("CsMsgDeliver", {
        "chat": {"sToId": 1001, "sFromId": 10000, "sMsgId": "w-1", "encrypt": 0},
        "seq": 41, "unread": 1, "sysCode": CS_SYS_CODE["CS_SYS_WELCOME"],
        "contentType": CS_MSG_TYPE["CS_SYSTEM_MSG"],
    }))
    heartbeat = frame.build_frame(0x0001, b"")
    c = _ws_client([welcome, heartbeat])
    # ACK 要等客户端发出帧之后才知道 clientMsgId，这里固定 clientMsgId 预置 ACK
    c.ws.frames.append(frame.build_frame(CS_CHAT_ACK, encode("CsChatAck", {
        "ack": {"sUserId": 1001, "sMsgId": "cid-1", "sendtime": 1, "errcode": NON_ERR}, "seq": 42,
    })))
    sent = c.send_text("你好", client_msg_id="cid-1")
    assert sent == {"errcode": NON_ERR, "seq": 42, "sendtime": 1, "client_msg_id": "cid-1"}

    cmd, body = frame.parse_frame(c.ws.sent[0])
    assert cmd == CS_CHAT
    up = decode("CsChat", body)
    assert up["contentType"] == CS_MSG_TYPE["CS_TEXT_MSG"] and up["clientVersion"] == "2.31.0"
    chat = up["chat"]
    assert (chat["sToId"], chat["sFromId"], chat["sMsgId"]) == (10000, 1001, "cid-1")
    assert chat["msgType"] == CS_CHAT_MSG_TYPE and chat["encrypt"] == 1 and chat["encryptVersion"] == "v7"
    bc = decode("BContent", chat["sContent"])
    plain = zero_unpad(tea_decrypt(bc["cipherData"], _rsa_decrypt_pkcs1v15(bc["secretKey"])))
    assert decode("BMessage", plain)["content"] == "你好"

    got = c.recv_deliver(match=lambda m: m["sysCode"] == CS_SYS_CODE["CS_SYS_WELCOME"])
    assert got["seq"] == 41, "先到的欢迎语应从缓冲区里取到"


def test_ws_expect_no_cs_times_out():
    c = _ws_client([])
    assert c.expect_no_cs(CS_MSG_DELIVER, timeout=0.2) is True


def test_ws_read_and_deliver_ack_frames():
    c = _ws_client([frame.build_frame(CS_READ_ACK, bytes.fromhex("082b18808002"))])
    ack = c.read(43)
    assert ack["readSeq"] == 43 and ack["errcode"] == NON_ERR
    c.deliver_ack({"chat": {"sFromId": 10000, "sToId": 1001, "sMsgId": "m-9", "msgTime": 1764750000123}})
    (cmd1, body1), (cmd2, body2) = [frame.parse_frame(x) for x in c.ws.sent]
    assert (cmd1, body1.hex()) == (CS_READ, "082b")
    assert (cmd2, body2.hex()) == (CS_MSG_DELIVER_ACK, "08904e10e9071a036d2d3920fbffaf9aae33")

# ── 会员侧零填充（老 IM TEA 规则）：明文是 BMessage 的 protobuf，去填充按字段边界，teaKey 末字节 0x00 不能被截断 ──


def _bmessage_with_tea_key_tail_zero():
    # contentType=1；field 23（bytes，teaKey，16 字节，末字节 0x00）
    return b"\x08\x01" + b"\xba\x01\x10" + b"\x11" * 15 + b"\x00"


@pytest.mark.parametrize(
    "plain",
    [
        b"\x08\x01",  # 短明文
        b"\x08\x00",  # varint 值 0 是合法字段值
        b"\x0a\x03abc\x08\x08",  # 整块长度（无额外补齐）
        _bmessage_with_tea_key_tail_zero(),  # 末尾 teaKey 末字节为 0x00
    ],
)
def test_zero_pad_roundtrip_keeps_protobuf_tail(plain):
    padded = zero_pad(plain)
    assert len(padded) % 8 == 0
    assert 0 <= len(padded) - len(plain) < 8
    assert padded[len(plain):] == b"\x00" * (len(padded) - len(plain))
    assert zero_unpad(padded) == plain


@pytest.mark.parametrize(
    "bad",
    [
        b"\x01" * 8,  # 字段号 0
        b"\x0a\x10abc" + b"\x00" * 3,  # 长度前缀超出实际字节
        b"\x08\x01" + b"\x00" * 5 + b"\x01",  # 补齐区含非零字节
        b"\x00" * 8,  # 整块全零，补齐超过 7 字节（无正文）
    ],
)
def test_zero_unpad_rejects_non_protobuf(bad):
    with pytest.raises(ValueError):
        zero_unpad(bad)
