"""会员上行密文：RSA + TEA 混合加密（纯 Python，不引入新依赖）。

和服务端的约定（sync-dm-im/crypto-srv/handler/cs_member.go 的 CsToStored）：
1. 明文是 BMessage 序列化，补零到 8 的整数倍（正好整块不补），服务端解密后剥掉末尾的 0。
2. 随机 16 字节 TEA 密钥，16 轮，按 dm-common/utils/tea_encrypt 的 TeaEncryptBytes 加密
   （小端，只加密完整的块）。
3. TEA 密钥用私人助理的 App 公钥（/cs/v1/key 的 assistantPublicKey，PKIX PEM）做 RSA PKCS#1 v1.5 加密。
4. 结果放进 BContent{secretKey=1, cipherData=2}，序列化后作为 MESChat.sContent，encrypt=1，
   encryptVersion 填 /cs/v1/key 的 assistantKeyVer。

客服回复（assistant-gateway POST /sessions/:id/messages）的 body 是明文 BMessage 的 Base64，不加密。

TEA 和 PKCS#1 填充的正确性由 tests/test_06_member_ws_codec.py 的参考向量保证。
"""

import base64
import os
import struct

from cs_test.member_codec import encode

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
    """客户端约定：补零到 block 的整数倍，正好整块时不补（同 crypto-srv 的 zeroPad）。"""
    rem = len(data) % block
    return bytes(data) + b"\x00" * ((block - rem) % block)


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


__all__ = [
    "tea_encrypt", "tea_decrypt", "zero_pad", "load_rsa_public_key", "rsa_encrypt_pkcs1v15",
    "text_bmessage", "member_cipher", "bi_reply_body",
]
