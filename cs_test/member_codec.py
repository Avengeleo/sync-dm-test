"""私人助理会员侧 protobuf 编解码（手写，不依赖生成代码）。

字段号和类型与 sync-dm-im/im-common/proto/assistantsrv/assistant_client.proto 保持一致。
只覆盖自测需要的消息：CsSummary、CsMsgBySeq、CsRead、CsMute 及其依赖的 CsMsg、CsCipher。
编码按字段号升序输出，和 protoc --encode 的结果逐字节一致（见 tests/test_04_member_codec.py 的参考向量）。

用法：
    from cs_test.member_codec import encode, decode
    body = encode("CsSummaryReq", {"clientType": 2, "userId": 1001})
    resp = decode("CsSummaryResp", body)
"""

# 枚举：proto 里是 int，这里给出常用名字，便于测试书写。
CS_DIRECTION = {"CS_DIRECTION_UNKNOWN": 0, "CS_DIRECTION_OLDER": 1, "CS_DIRECTION_NEWER": 2}
CS_SENDER_TYPE = {"CS_SENDER_UNKNOWN": 0, "CS_SENDER_USER": 1, "CS_SENDER_ASSISTANT": 2, "CS_SENDER_SYSTEM": 3}
CS_MSG_TYPE = {
    "CS_MSG_UNKNOWN": 0, "CS_TEXT_MSG": 1, "CS_IMAGE_MSG": 2, "CS_FILE_MSG": 3,
    "CS_VOICE_MSG": 4, "CS_VIDEO_MSG": 5, "CS_SYSTEM_MSG": 10,
}

# 字段：名字 -> (字段号, 类型)。类型：int32 / int64 / uint32 / bool / string / bytes / enum / map / 消息名 / repeated 消息名
SCHEMA = {
    "CsCipher": {
        "keyVersion": (1, "string"),
        "secretKey": (2, "bytes"),
        "cipherData": (3, "bytes"),
    },
    "CsMsg": {
        "msgId": (1, "string"),
        "seq": (2, "int64"),
        "senderType": (3, "enum"),
        "msgType": (4, "enum"),
        "cipher": (5, "CsCipher"),
        "sysCode": (6, "enum"),
        "sysText": (7, "string"),
        "serverTime": (8, "int64"),
        "clientMsgId": (9, "string"),
        "clientType": (10, "uint32"),
    },
    "CsSummaryReq": {
        "clientType": (1, "uint32"),
        "userId": (100, "int64"),
    },
    "CsSummaryResp": {
        "code": (1, "int32"),
        "msg": (2, "string"),
        "unread": (3, "uint32"),
        "readSeq": (4, "int64"),
        "lastMsg": (5, "CsMsg"),
        "names": (6, "map"),
        "iconUrl": (7, "string"),
        "profileVer": (8, "int64"),
        "mute": (9, "bool"),
    },
    "CsMsgBySeqReq": {
        "direction": (1, "enum"),
        "baseSeq": (2, "int64"),
        "count": (3, "uint32"),
        "clientType": (4, "uint32"),
        "userId": (100, "int64"),
    },
    "CsMsgBySeqResp": {
        "code": (1, "int32"),
        "msg": (2, "string"),
        "msgs": (3, "repeated CsMsg"),
        "maxSeq": (4, "int64"),
        "minSeq": (5, "int64"),
        "nextSeq": (6, "int64"),
        "hasMore": (7, "bool"),
    },
    "CsKeyReq": {
        "userId": (100, "int64"),
    },
    "CsKeyResp": {
        "code": (1, "int32"),
        "msg": (2, "string"),
        "assistantKeyVer": (3, "string"),
        "assistantPublicKey": (4, "string"),
        "assistantUid": (5, "int64"),
    },
    "CsReadReq": {
        "readSeq": (1, "int64"),
        "clientType": (2, "uint32"),
        "userId": (100, "int64"),
    },
    "CsReadResp": {
        "code": (1, "int32"),
        "msg": (2, "string"),
        "unread": (3, "uint32"),
        "readSeq": (4, "int64"),
    },
    "CsMuteReq": {
        "mute": (1, "bool"),
        "clientType": (2, "uint32"),
        "userId": (100, "int64"),
    },
    "CsMuteResp": {
        "code": (1, "int32"),
        "msg": (2, "string"),
        "mute": (3, "bool"),
    },
}

_VARINT, _FIXED64, _LEN, _FIXED32 = 0, 1, 2, 5


def _varint(n):
    n &= (1 << 64) - 1  # 负数按 64 位补码编码（int32/int64 的 proto 规则）
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _read_varint(buf, pos):
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def _tag(num, wire):
    return _varint((num << 3) | wire)


def _encode_scalar(num, typ, value, out):
    if typ in ("int32", "int64", "uint32", "enum"):
        if value:
            out += _tag(num, _VARINT) + _varint(int(value))
    elif typ == "bool":
        if value:
            out += _tag(num, _VARINT) + _varint(1)
    elif typ == "string":
        data = value.encode("utf-8") if value else b""
        if data:
            out += _tag(num, _LEN) + _varint(len(data)) + data
    elif typ == "bytes":
        if value:
            out += _tag(num, _LEN) + _varint(len(value)) + bytes(value)
    else:
        raise ValueError(f"unknown scalar type {typ}")


def encode(msg_name, values):
    """按 SCHEMA 编码；values 里没有的字段或零值字段不输出（proto3 规则）。"""
    schema = SCHEMA[msg_name]
    out = bytearray()
    for name, (num, typ) in sorted(schema.items(), key=lambda kv: kv[1][0]):
        if name not in values or values[name] is None:
            continue
        value = values[name]
        if typ in ("int32", "int64", "uint32", "enum", "bool", "string", "bytes"):
            _encode_scalar(num, typ, value, out)
        elif typ == "map":
            for k, v in sorted(value.items()):
                entry = bytearray()
                _encode_scalar(1, "string", k, entry)
                _encode_scalar(2, "string", v, entry)
                out += _tag(num, _LEN) + _varint(len(entry)) + bytes(entry)
        elif typ.startswith("repeated "):
            sub = typ.split(" ", 1)[1]
            for item in value:
                body = encode(sub, item)
                out += _tag(num, _LEN) + _varint(len(body)) + body
        else:  # 单个子消息
            if value:
                body = encode(typ, value)
                out += _tag(num, _LEN) + _varint(len(body)) + body
    return bytes(out)


def _to_int32(v):
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v >= (1 << 31) else v


def _to_int64(v):
    v &= (1 << 64) - 1
    return v - (1 << 64) if v >= (1 << 63) else v


def _default(typ):
    if typ in ("int32", "int64", "uint32", "enum"):
        return 0
    if typ == "bool":
        return False
    if typ == "string":
        return ""
    if typ == "bytes":
        return b""
    if typ == "map":
        return {}
    if typ.startswith("repeated "):
        return []
    return None  # 子消息未出现时为 None


def decode(msg_name, buf):
    """解码为 dict。schema 里所有字段都会出现，未返回的字段取默认值。"""
    schema = SCHEMA[msg_name]
    by_num = {num: (name, typ) for name, (num, typ) in schema.items()}
    result = {name: _default(typ) for name, (_, typ) in schema.items()}
    pos = 0
    buf = bytes(buf)
    while pos < len(buf):
        key, pos = _read_varint(buf, pos)
        num, wire = key >> 3, key & 7
        if num not in by_num:
            pos = _skip(buf, pos, wire)
            continue
        name, typ = by_num[num]
        if wire == _VARINT:
            raw, pos = _read_varint(buf, pos)
            if typ == "int32":
                result[name] = _to_int32(raw)
            elif typ == "int64":
                result[name] = _to_int64(raw)
            elif typ == "bool":
                result[name] = bool(raw)
            else:  # uint32 / enum
                result[name] = raw
        elif wire == _LEN:
            length, pos = _read_varint(buf, pos)
            chunk = buf[pos:pos + length]
            if len(chunk) != length:
                raise ValueError("truncated length-delimited field")
            pos += length
            if typ == "string":
                result[name] = chunk.decode("utf-8")
            elif typ == "bytes":
                result[name] = bytes(chunk)
            elif typ == "map":
                k, v = _decode_map_entry(chunk)
                result[name][k] = v
            elif typ.startswith("repeated "):
                result[name].append(decode(typ.split(" ", 1)[1], chunk))
            else:
                result[name] = decode(typ, chunk)
        else:
            raise ValueError(f"unexpected wire type {wire} for {msg_name}.{name}")
    return result


def _decode_map_entry(chunk):
    k, v = "", ""
    pos = 0
    while pos < len(chunk):
        key, pos = _read_varint(chunk, pos)
        num, wire = key >> 3, key & 7
        if wire != _LEN:
            pos = _skip(chunk, pos, wire)
            continue
        length, pos = _read_varint(chunk, pos)
        text = chunk[pos:pos + length].decode("utf-8")
        pos += length
        if num == 1:
            k = text
        elif num == 2:
            v = text
    return k, v


def _skip(buf, pos, wire):
    if wire == _VARINT:
        _, pos = _read_varint(buf, pos)
        return pos
    if wire == _FIXED64:
        return pos + 8
    if wire == _LEN:
        length, pos = _read_varint(buf, pos)
        return pos + length
    if wire == _FIXED32:
        return pos + 4
    raise ValueError(f"unsupported wire type {wire}")


__all__ = ["encode", "decode", "SCHEMA", "CS_DIRECTION", "CS_SENDER_TYPE", "CS_MSG_TYPE"]
