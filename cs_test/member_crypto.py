"""会员上行密文：RSA + TEA 混合加密（纯 Python，不引入新依赖）。

和服务端的约定（sync-dm-im/crypto-srv/handler/cs_member.go 的 CsToStored）：
1. 明文是 BMessage 序列化，按 PKCS#7 补齐到 8 的整数倍（整块时补满 8 个字节，每个字节值为补齐长度），
   服务端解密后严格去补齐（校验失败直接拒绝）。
2. 随机 16 字节 TEA 密钥，16 轮，按 dm-common/utils/tea_encrypt 的 TeaEncryptBytes 加密
   （小端，只加密完整的块）。
3. TEA 密钥用私人助理的 App 公钥（/cs/v1/key 的 assistantPublicKey，PKIX PEM）做 RSA PKCS#1 v1.5 加密。
4. 结果放进 BContent{secretKey=1, cipherData=2}，序列化后作为 MESChat.sContent，encrypt=1，
   encryptVersion 填 /cs/v1/key 的 assistantKeyVer。

客服回复（assistant-gateway POST /sessions/:id/messages）的 body 是明文 BMessage 的 Base64，不加密。

TEA 和 PKCS#1 填充的正确性由 tests/test_06_member_ws_codec.py 的参考向量保证。
"""

import base64
import hashlib
import os
import struct
import uuid

from cs_test.member_codec import (
    BM_CONTENT_TYPE, FILE_ENCRYPT_SIMPLE, FILE_ENCRYPT_WHOLE, FILE_HEAD_ENCRYPT_BYTES, LOGIC_TYPE_ASSISTANT,
    encode,
)

TEA_DELTA = 0x9E3779B9
TEA_ROUNDS = 16
TEA_BLOCK = 8
TEA_KEY_LEN = 16
_MASK = 0xFFFFFFFF


def _tea_key_words(key):
    key = bytes(key)[:TEA_KEY_LEN].ljust(TEA_KEY_LEN, b"\x00")  # 和 Go 一样：长了截断、短了补零
    return struct.unpack("<4I", key)


def tea_encrypt(data, key, rounds=TEA_ROUNDS):
    """同 TeaEncryptBytes：逐个 8 字节块加密，末尾不足一块的字节原样保留。"""
    k0, k1, k2, k3 = _tea_key_words(key)
    out = bytearray(data)
    for off in range(0, len(out) - len(out) % TEA_BLOCK, TEA_BLOCK):
        v0, v1 = struct.unpack_from("<2I", out, off)
        s = 0
        for _ in range(rounds):
            s = (s + TEA_DELTA) & _MASK
            v0 = (v0 + ((((v1 << 4) + k0) & _MASK) ^ ((v1 + s) & _MASK) ^ (((v1 >> 5) + k1) & _MASK))) & _MASK
            v1 = (v1 + ((((v0 << 4) + k2) & _MASK) ^ ((v0 + s) & _MASK) ^ (((v0 >> 5) + k3) & _MASK))) & _MASK
        struct.pack_into("<2I", out, off, v0, v1)
    return bytes(out)


def tea_decrypt(data, key, rounds=TEA_ROUNDS):
    """同 TeaDecryptBytes，测试里做往返校验用。"""
    k0, k1, k2, k3 = _tea_key_words(key)
    out = bytearray(data)
    for off in range(0, len(out) - len(out) % TEA_BLOCK, TEA_BLOCK):
        v0, v1 = struct.unpack_from("<2I", out, off)
        s = (TEA_DELTA * rounds) & _MASK
        for _ in range(rounds):
            v1 = (v1 - ((((v0 << 4) + k2) & _MASK) ^ ((v0 + s) & _MASK) ^ (((v0 >> 5) + k3) & _MASK))) & _MASK
            v0 = (v0 - ((((v1 << 4) + k0) & _MASK) ^ ((v1 + s) & _MASK) ^ (((v1 >> 5) + k1) & _MASK))) & _MASK
            s = (s - TEA_DELTA) & _MASK
        struct.pack_into("<2I", out, off, v0, v1)
    return bytes(out)


def zero_pad(data, block=TEA_BLOCK):
    """老 IM TEA 零填充：末尾补 0x00 到 block 的整数倍（已是整块且非空时不额外补块，同 crypto-srv memberPad）。"""
    data = bytes(data)
    rem = len(data) % block
    if data and rem == 0:
        return data
    return data + b"\x00" * (block - rem)


def _read_varint(buf, pos):
    val = 0
    for i in range(10):
        if pos + i >= len(buf):
            raise ValueError("member plain: truncated varint")
        b = buf[pos + i]
        val |= (b & 0x7F) << (7 * i)
        if not b & 0x80:
            return val, pos + i + 1
    raise ValueError("member plain: bad varint")


def zero_unpad(data, block=TEA_BLOCK):
    """去会员侧零填充（同 crypto-srv memberUnpad）。明文是 BMessage 的 protobuf 序列化，不能直接剥尾部 0x00
    （teaKey 末字节可能是 0x00）。按 protobuf 字段边界逐个消费：边界上的 0x00 不是合法字段号，
    所以遇到它时剩余字节必须全为 0 且不超过 block-1 个，才是填充；否则抛 ValueError。"""
    data = bytes(data)
    if not data or len(data) % block:
        raise ValueError("member padding: bad length")
    pos = 0
    while pos < len(data):
        if data[pos] == 0:
            rest = data[pos:]
            if len(rest) >= block:
                raise ValueError("member padding: too long")
            if rest.strip(b"\x00"):
                raise ValueError("member padding: bad pad bytes")
            return data[:pos]
        tag, pos = _read_varint(data, pos)
        num, wt = tag >> 3, tag & 7
        if num < 1:
            raise ValueError("member plain: bad tag")
        if wt == 0:
            _, pos = _read_varint(data, pos)
        elif wt == 1:
            pos += 8
        elif wt == 2:
            ln, pos = _read_varint(data, pos)
            pos += ln
        elif wt == 5:
            pos += 4
        else:
            raise ValueError("member plain: unsupported wire type")
        if pos > len(data):
            raise ValueError("member plain: bad field")
    return data


def pkcs7_pad(data, block=TEA_BLOCK):
    """客户端约定：PKCS#7 补齐到 block 的整数倍，整块时补满一块（同 crypto-srv 的 memberPad）。"""
    n = block - len(data) % block  # 1..block
    return bytes(data) + bytes([n]) * n


def pkcs7_unpad(data, block=TEA_BLOCK):
    """严格去 PKCS#7 补齐（同 crypto-srv 的 memberUnpad）：长度须为 block 的正整数倍，
    末字节 n 在 1..block，末 n 个字节都等于 n，否则抛 ValueError。"""
    data = bytes(data)
    if not data or len(data) % block:
        raise ValueError("member padding: bad length")
    n = data[-1]
    if n < 1 or n > block:
        raise ValueError("member padding: bad pad length")
    if data[-n:] != bytes([n]) * n:
        raise ValueError("member padding: bad pad bytes")
    return data[:-n]


# ── RSA 公钥（PEM → n, e），只实现 DER 里用到的 SEQUENCE、INTEGER、BIT STRING ──

def _der_read(buf, pos):
    """读一个 TLV，返回 (tag, value, 下一个位置)。"""
    tag = buf[pos]
    length = buf[pos + 1]
    pos += 2
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(buf[pos:pos + n], "big")
        pos += n
    value = buf[pos:pos + length]
    if len(value) != length:
        raise ValueError("DER 长度越界")
    return tag, value, pos + length


def _der_rsa_public_key(der):
    """RSAPublicKey ::= SEQUENCE { modulus INTEGER, publicExponent INTEGER }"""
    tag, seq, _ = _der_read(der, 0)
    if tag != 0x30:
        raise ValueError("RSAPublicKey 不是 SEQUENCE")
    tag, n, pos = _der_read(seq, 0)
    tag2, e, _ = _der_read(seq, pos)
    if tag != 0x02 or tag2 != 0x02:
        raise ValueError("RSAPublicKey 字段不是 INTEGER")
    return int.from_bytes(n, "big"), int.from_bytes(e, "big")


def load_rsa_public_key(pem):
    """支持 PKIX（-----BEGIN PUBLIC KEY-----，服务端 x509.ParsePKIXPublicKey 用的格式）
    和 PKCS#1（-----BEGIN RSA PUBLIC KEY-----）。返回 (n, e)。"""
    lines = [ln.strip() for ln in pem.strip().splitlines()]
    if not lines or not lines[0].startswith("-----BEGIN "):
        raise ValueError("不是 PEM")
    header = lines[0]
    der = base64.b64decode("".join(ln for ln in lines[1:] if not ln.startswith("-----")))
    if "RSA PUBLIC KEY" in header:
        return _der_rsa_public_key(der)
    if "PUBLIC KEY" not in header:
        raise ValueError(f"不支持的 PEM 类型: {header}")
    # SubjectPublicKeyInfo ::= SEQUENCE { algorithm AlgorithmIdentifier, subjectPublicKey BIT STRING }
    tag, spki, _ = _der_read(der, 0)
    if tag != 0x30:
        raise ValueError("SubjectPublicKeyInfo 不是 SEQUENCE")
    _, _, pos = _der_read(spki, 0)  # 跳过 AlgorithmIdentifier
    tag, bits, _ = _der_read(spki, pos)
    if tag != 0x03 or not bits or bits[0] != 0:
        raise ValueError("subjectPublicKey 不是 BIT STRING")
    return _der_rsa_public_key(bits[1:])


def rsa_encrypt_pkcs1v15(msg, n, e, rand=os.urandom):
    """RSAES-PKCS1-v1_5：EM = 00 02 PS 00 M，PS 为至少 8 个非零随机字节。"""
    k = (n.bit_length() + 7) // 8
    if len(msg) > k - 11:
        raise ValueError("明文太长")
    ps = bytearray()
    while len(ps) < k - len(msg) - 3:
        ps += bytes(b for b in rand(k) if b)  # 去掉 0 字节
    em = b"\x00\x02" + bytes(ps[:k - len(msg) - 3]) + b"\x00" + bytes(msg)
    return pow(int.from_bytes(em, "big"), e, n).to_bytes(k, "big")


# ── 业务层 ──

def text_bmessage(text):
    """文字消息的明文 BMessage（contentType=1）。"""
    return encode("BMessage", {"contentType": 1, "content": text})


def member_cipher(plain, public_pem, tea_key=None, rand=os.urandom):
    """会员上行：明文 BMessage → BContent 序列化（MESChat.sContent）。"""
    tea_key = tea_key or rand(TEA_KEY_LEN)
    n, e = load_rsa_public_key(public_pem)
    return encode("BContent", {
        "secretKey": rsa_encrypt_pkcs1v15(tea_key, n, e, rand),
        "cipherData": tea_encrypt(zero_pad(plain), tea_key),
    })


def bi_reply_body(text):
    """客服回复接口的 body 字段：明文 BMessage 的 Base64。"""
    return base64.b64encode(text_bmessage(text)).decode("ascii")


# ── 附件（图片、文件、语音、视频）──
# 服务端不参与上传：客户端把附件加密后直传对象存储，再把地址、teaKey 等放进加密的 BMessage 发出去。
# 这里只造「消息体」，不真的上传（对象存储的上传凭证由业务服务器发放，黑盒自测拿不到）。

ATTACH_KINDS = ("image", "file", "voice", "video")
# 附件种类 → CsMsgType（CS_CHAT.contentType、客服回复的 msgType）。注意文件是 3，明文 BMessage 里是 11；
# 视频是 5，明文里是 3（2026-12-11 放开，BI 也能发）
CS_MSG_TYPE_OF = {"text": 1, "image": 2, "file": 3, "voice": 4, "video": 5}


def encrypt_attachment(data, tea_key, kind):
    """附件文件本身的加密：图片、语音、视频整体 TEA；文件只加密文件头 32 字节。长度都不变。"""
    if kind == "file":
        head = tea_encrypt(bytes(data[:FILE_HEAD_ENCRYPT_BYTES]), tea_key)
        return head + bytes(data[FILE_HEAD_ENCRYPT_BYTES:])
    if kind in ("image", "voice", "video"):
        return tea_encrypt(data, tea_key)
    raise ValueError(f"不是附件种类：{kind}")


def decrypt_attachment(data, tea_key, kind):
    if kind == "file":
        head = tea_decrypt(bytes(data[:FILE_HEAD_ENCRYPT_BYTES]), tea_key)
        return head + bytes(data[FILE_HEAD_ENCRYPT_BYTES:])
    if kind in ("image", "voice", "video"):
        return tea_decrypt(data, tea_key)
    raise ValueError(f"不是附件种类：{kind}")


def attachment_bmessage(kind, url, tea_key, md5, size_bytes, thumb_url="", thumb_data=b"",
                        width=0, height=0, duration=0, name="", extension=""):
    """四种附件的明文 BMessage 字段（dict，交给 member_codec.encode("BMessage", …)）。

    按客户端开发指南 5.3：所有私人助理消息 logicType=1；fileLength 是 KB（向上取整）。
    没有用到的字段不放（图片没有 fielName，语音没有 width 等）。
    地址照单聊（2026-12-11，H5 SDK）写 content，同时写 url（私人助理 iOS 按 url 取），和 BI 前端一致。
    视频封面内嵌在 thumbData，整体加密。
    语音照单聊（2026-12-11）：Ogg Speex、duration 毫秒、整体加密写 fileEncryptType 3，和 BI 前端一致。
    """
    kb = -(-int(size_bytes) // 1024)
    common = {"logicType": LOGIC_TYPE_ASSISTANT, "url": url, "content": url, "teaKey": bytes(tea_key), "MD5": md5,
              "fileLength": kb, "extension": extension}
    if kind == "image":
        return {**common, "contentType": BM_CONTENT_TYPE["image"], "thumbUrl": thumb_url,
                "thumbData": bytes(thumb_data), "width": width, "height": height,
                "imageType": 1 if extension == "gif" else 0}
    if kind == "file":
        return {**common, "contentType": BM_CONTENT_TYPE["file"], "fielName": name,
                "fileEncryptType": FILE_ENCRYPT_SIMPLE}
    if kind == "voice":
        return {**common, "contentType": BM_CONTENT_TYPE["voice"], "duration": duration,
                "fileEncryptType": FILE_ENCRYPT_WHOLE}
    if kind == "video":
        return {**common, "contentType": BM_CONTENT_TYPE["video"], "thumbData": bytes(thumb_data),
                "duration": duration, "width": width, "height": height, "fileEncryptType": FILE_ENCRYPT_WHOLE}
    raise ValueError(f"不是附件种类：{kind}")


def sample_attachment(kind, thumb_bytes=0, rand=os.urandom):
    """造一条自测用的附件消息体：随机文件内容 → 按规则加密 → 算 MD5、大小 → 地址指向不存在的域名。

    返回 (BMessage 字段 dict, 原文件字节)。thumb_bytes 是图片一档内嵌缩略图（客户端上限 32KB）、
    视频封面（单聊上限 24KB）的字节数。视频只造 64KB，够验证格式，Python 的 TEA 慢，不造真实大小。
    """
    samples = {
        "image": dict(size=48 * 1024, extension="jpg", width=640, height=480),
        "file": dict(size=200 * 1024, extension="pdf", name="cs-selftest-合同.pdf"),
        "voice": dict(size=30 * 1024, extension="ogg", duration=7000),
        "video": dict(size=64 * 1024, extension="mp4", width=1280, height=720, duration=75),
    }
    s = samples[kind]
    raw = rand(s["size"])
    tea_key = rand(TEA_KEY_LEN)
    cipher = encrypt_attachment(raw, tea_key, kind)  # 真实上传的就是这份密文，这里只用来算对象大小
    token = uuid.uuid4().hex
    host = "https://cs-selftest.invalid"  # .invalid 保证不会解析到真实地址，没有真的上传
    bm = attachment_bmessage(
        kind,
        url=f"{host}/{kind}/{token}",
        tea_key=tea_key,
        md5=hashlib.md5(raw).hexdigest(),
        size_bytes=len(cipher),
        thumb_url=f"{host}/{kind}/{token}_thumb" if kind == "image" else "",
        thumb_data=rand(thumb_bytes) if kind in ("image", "video") else b"",
        width=s.get("width", 0), height=s.get("height", 0), duration=s.get("duration", 0),
        name=s.get("name", ""), extension=s["extension"],
    )
    return bm, raw


def bi_reply_body_of(bmessage):
    """客服回复接口的 body 字段：任意明文 BMessage（dict）的 Base64。"""
    return base64.b64encode(encode("BMessage", bmessage)).decode("ascii")


__all__ = [
    "tea_encrypt", "tea_decrypt", "zero_pad", "zero_unpad", "pkcs7_pad", "pkcs7_unpad", "load_rsa_public_key", "rsa_encrypt_pkcs1v15",
    "text_bmessage", "member_cipher", "bi_reply_body",
    "ATTACH_KINDS", "CS_MSG_TYPE_OF", "encrypt_attachment", "decrypt_attachment",
    "attachment_bmessage", "sample_attachment", "bi_reply_body_of",
]
