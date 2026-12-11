"""附件（图片、文件、语音、视频）消息体的离线自测（不需要任何服务）。

服务端不参与附件上传：附件地址、文件密钥、文件名等都在加密的 BMessage 里，CS_CHAT 帧上只有 contentType。
这里验证自测用的编码和加密和真实实现一致：

- BMessage 的参考向量由 BI 前端的 `src/components/CsConsole/message/bmessage.js`（protobufjs，字段号取自
  channel-job/proto/im.app.msg.proto）对同样的字段编码得到，Python 编码必须逐字节一致。
- 附件文件本身的加密规则（客户端开发指南第 10 节）：图片、语音、视频整体 TEA，文件只加密文件头 32 字节，长度都不变。
- 会员发附件的上行帧：contentType 是 CsMsgType（文件为 3、视频为 5），明文 BMessage 里文件的 contentType 是 11、视频是 3。
- 2026-12-11 照单聊（H5 SDK k2-im 0.3.1）：附件地址 content、url 都写；文件 fileEncryptType 2（只加密文件头）、视频 3（整体）；
  内嵌缩略图 thumbData 是明文。视频 2026-12-11 放开，BI 也能发。
- 语音 2026-12-11 照单聊：Ogg Speex（extension ogg）、duration 毫秒、整体加密 fileEncryptType 3，BI 也能发。

对应验收：4、5（图片、文件、语音收发）、19、20（正文只有密文）。
"""

import base64
import hashlib

import pytest

from cs_test.member_codec import BM_CONTENT_TYPE, CS_CHAT_MSG_TYPE, CS_MSG_TYPE, decode, encode
from cs_test.member_crypto import (
    ATTACH_KINDS,
    CS_MSG_TYPE_OF,
    attachment_bmessage,
    bi_reply_body_of,
    decrypt_attachment,
    encrypt_attachment,
    zero_unpad,
    sample_attachment,
    tea_decrypt,
)
from cs_test.member_ws import CS_CHAT, CS_CHAT_ACK, NON_ERR
from cs_test.tests.test_06_member_ws_codec import _rsa_decrypt_pkcs1v15, _ws_client
from im_test import frame

pytestmark = [pytest.mark.cs]

_KEY = bytes(range(16))
_MD5 = "d41d8cd98f00b204e9800998ecf8427e"


def _url(kind):
    return f"https://cs-selftest.invalid/{kind}/abc"


# (种类, 字段, bmessage.js 编码出的 Base64)
VECTORS = [
    (
        "image",
        dict(contentType=2, logicType=1, url=_url("image"), content=_url("image"), thumbUrl=_url("image") + "_thumb",
             thumbData=bytes([1, 2, 3, 4]), width=640, height=480, fileLength=48, MD5=_MD5, teaKey=_KEY,
             extension="jpg"),
        "CAISJWh0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxpZC9pbWFnZS9hYmMiK2h0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxpZC9pbWFn"
        "ZS9hYmNfdGh1bWJIMFIgZDQxZDhjZDk4ZjAwYjIwNGU5ODAwOTk4ZWNmODQyN2VqJWh0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxp"
        "ZC9pbWFnZS9hYmOgAQGoAYAFsAHgA7oBEAABAgMEBQYHCAkKCwwNDg/KAQQBAgME4gEDanBn",
    ),
    (
        "file",
        dict(contentType=11, logicType=1, url=_url("file"), content=_url("file"), fielName="合同.pdf", fileLength=200,
             MD5=_MD5, teaKey=_KEY, fileEncryptType=2, extension="pdf"),
        "CAsSJGh0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxpZC9maWxlL2FiY0jIAVIgZDQxZDhjZDk4ZjAwYjIwNGU5ODAwOTk4ZWNmODQy"
        "N2VqJGh0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxpZC9maWxlL2FiY6ABAboBEAABAgMEBQYHCAkKCwwNDg/AAQLiAQNwZGb6AQrl"
        "kIjlkIwucGRm",
    ),
    (
        "voice",
        dict(contentType=4, logicType=1, url=_url("voice"), content=_url("voice"), duration=7000, fileLength=30,
             MD5=_MD5, teaKey=_KEY, fileEncryptType=3, extension="ogg"),
        "CAQSJWh0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxpZC92b2ljZS9hYmMY2DZIHlIgZDQxZDhjZDk4ZjAwYjIwNGU5ODAwOTk4ZWNm"
        "ODQyN2VqJWh0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxpZC92b2ljZS9hYmOgAQG6ARAAAQIDBAUGBwgJCgsMDQ4PwAED4gEDb2dn",
    ),
    (
        "video",
        dict(contentType=3, logicType=1, content=_url("video"), url=_url("video"), thumbData=bytes([1, 2, 3, 4]),
             duration=75, width=1280, height=720, fileLength=2048, MD5=_MD5, teaKey=_KEY, fileEncryptType=3,
             extension="mp4"),
        "CAMSJWh0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxpZC92aWRlby9hYmMYS0iAEFIgZDQxZDhjZDk4ZjAwYjIwNGU5ODAwOTk4ZWNm"
        "ODQyN2VqJWh0dHBzOi8vY3Mtc2VsZnRlc3QuaW52YWxpZC92aWRlby9hYmOgAQGoAYAKsAHQBboBEAABAgMEBQYHCAkKCwwNDg/A"
        "AQPKAQQBAgME4gEDbXA0",
    ),
]


@pytest.mark.parametrize("kind,values,b64", VECTORS, ids=[v[0] for v in VECTORS])
def test_bmessage_matches_bi_frontend(kind, values, b64):
    """Python 编码和 BI 前端（protobufjs）逐字节一致，解码结果一致。"""
    want = base64.b64decode(b64)
    assert encode("BMessage", values) == want
    got = decode("BMessage", want)
    for k, v in values.items():
        assert got[k] == v, f"{kind}.{k}: {got[k]!r} != {v!r}"


def test_content_type_mapping():
    """CsMsgType 和明文 BMessage.contentType 的对应：文件在前者是 3，在后者是 11；视频在前者是 5，在后者是 3。"""
    assert CS_MSG_TYPE_OF == {"text": 1, "image": 2, "file": 3, "voice": 4, "video": 5}
    assert BM_CONTENT_TYPE == {"text": 1, "image": 2, "video": 3, "voice": 4, "file": 11}
    assert CS_MSG_TYPE_OF["file"] == CS_MSG_TYPE["CS_FILE_MSG"] and CS_MSG_TYPE_OF["voice"] == CS_MSG_TYPE["CS_VOICE_MSG"]
    assert CS_MSG_TYPE_OF["video"] == CS_MSG_TYPE["CS_VIDEO_MSG"]


@pytest.mark.parametrize("kind", ATTACH_KINDS)
@pytest.mark.parametrize("size", [1, 7, 8, 31, 32, 33, 1000])
def test_attachment_encrypt_rules(kind, size):
    """图片、语音整体 TEA，文件只加密文件头 32 字节；长度不变；能解回原文。"""
    raw = bytes((i * 7 + 3) % 256 for i in range(size))
    enc = encrypt_attachment(raw, _KEY, kind)
    assert len(enc) == len(raw), "TEA 不改变长度"
    assert decrypt_attachment(enc, _KEY, kind) == raw
    if kind == "file":
        assert enc[32:] == raw[32:], "文件 32 字节之后原样保留"
        if size >= 8:
            assert enc[:8] != raw[:8], "文件头应被加密"
    else:
        whole = size - size % 8
        assert enc[whole:] == raw[whole:], "整体 TEA：末尾不足 8 字节保留明文"
        if size >= 8:
            assert enc[:whole] != raw[:whole]


@pytest.mark.parametrize("kind", ATTACH_KINDS)
def test_sample_attachment_fields(kind):
    bm, raw = sample_attachment(kind, thumb_bytes=32 * 1024)
    assert bm["logicType"] == 1 and bm["contentType"] == BM_CONTENT_TYPE[kind]
    assert bm["url"].startswith("https://cs-selftest.invalid/"), "地址必须指向 .invalid，不能是真实地址"
    assert bm["content"] == bm["url"], "地址照单聊写 content，url 也写一份"
    assert len(bm["teaKey"]) == 16 and bm["MD5"] == hashlib.md5(raw).hexdigest()
    assert bm["fileLength"] == -(-len(raw) // 1024), "fileLength 是 KB，向上取整"
    assert bm["extension"]
    if kind == "image":
        assert bm["width"] and bm["height"] and bm["thumbUrl"] and len(bm["thumbData"]) == 32 * 1024
    elif kind == "file":
        assert bm["fielName"].endswith(".pdf") and bm["fileEncryptType"] == 2, "只加密文件头照单聊写 2"
    elif kind == "video":
        assert bm["width"] and bm["height"] and bm["duration"] == 75 and len(bm["thumbData"]) == 32 * 1024
        assert bm["fileEncryptType"] == 3, "视频整体加密，fileEncryptType 3"
    else:
        assert bm["duration"] == 7000, "语音时长照单聊写毫秒"
        assert bm["extension"] == "ogg" and bm["fileEncryptType"] == 3, "Ogg Speex 整体加密"
    # 编码再解码，字段原样
    back = decode("BMessage", encode("BMessage", bm))
    for k, v in bm.items():
        assert back[k] == v, f"{kind}.{k}"


def test_sample_attachments_are_unique():
    """每次造的地址、密钥都不同（防止多条消息被服务端或用例误当成同一条）。"""
    a, _ = sample_attachment("image")
    b, _ = sample_attachment("image")
    assert a["url"] != b["url"] and a["teaKey"] != b["teaKey"]


@pytest.mark.parametrize("kind", ATTACH_KINDS)
def test_ws_send_attachment_frame(kind):
    """CS_CHAT 上行：contentType 是 CsMsgType，帧里没有附件字段；解密后是原来的 BMessage。"""
    bm, _ = sample_attachment(kind, thumb_bytes=1024)
    c = _ws_client([frame.build_frame(CS_CHAT_ACK, encode("CsChatAck", {
        "ack": {"sUserId": 1001, "sMsgId": "cid-a", "sendtime": 1, "errcode": NON_ERR}, "seq": 9,
    }))])
    sent = c.send_attachment(kind, bm, client_msg_id="cid-a")
    assert sent["seq"] == 9 and sent["errcode"] == NON_ERR

    cmd, body = frame.parse_frame(c.ws.sent[0])
    assert cmd == CS_CHAT
    up = decode("CsChat", body)
    assert up["contentType"] == CS_MSG_TYPE_OF[kind]
    chat = up["chat"]
    assert chat["msgType"] == CS_CHAT_MSG_TYPE and chat["encrypt"] == 1
    bc = decode("BContent", chat["sContent"])
    plain = zero_unpad(tea_decrypt(bc["cipherData"], _rsa_decrypt_pkcs1v15(bc["secretKey"])))
    got = decode("BMessage", plain)
    assert got["contentType"] == BM_CONTENT_TYPE[kind]
    for k, v in bm.items():
        assert got[k] == v, f"{kind}.{k}"


def test_bi_reply_body_of_round_trip():
    bm = attachment_bmessage("file", url=_url("file"), tea_key=_KEY, md5=_MD5, size_bytes=204800,
                             name="a.pdf", extension="pdf")
    got = decode("BMessage", base64.b64decode(bi_reply_body_of(bm)))
    assert got["contentType"] == 11 and got["fielName"] == "a.pdf" and got["fileLength"] == 200
