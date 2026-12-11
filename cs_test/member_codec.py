"""私人助理会员侧 protobuf 编解码（手写，不依赖生成代码）。

字段号和类型与 sync-dm-im/im-common/proto/assistantsrv/assistant_client.proto 保持一致。
只覆盖自测需要的消息：CsSummary、CsMsgBySeq、CsRead、CsMute 及其依赖的 CsMsg、CsCipher。
长连接帧体（0x7001～0x7008）的消息见 SCHEMA 后半段，字段号来自 im-common/proto/app/im.cs.proto、
im.msg.proto（MESChat 等）和 dm-common/utils/tea_encrypt/tea_proto/tea.proto（BContent、BMessage）。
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

# 字段：名字 -> (字段号, 类型)。类型：int32 / int64 / uint32 / uint64 / bool / string / bytes / enum / map / 消息名 / repeated 消息名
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
    # ── 长连接帧体（im.cs.proto），外层是单聊的 MESChat 封装 ──
    "MESChat": {
        "sToId": (1, "int64"),
        "sFromId": (2, "int64"),
        "sMsgId": (3, "string"),
        "msgType": (4, "uint32"),
        "msgTime": (5, "uint64"),
        "encrypt": (6, "uint32"),
        "sContent": (7, "bytes"),
        "extend": (10, "string"),
        "encryptVersion": (11, "string"),
        "parentMsgId": (12, "string"),
    },
    "MESChatAck": {
        "sUserId": (1, "int64"),
        "sMsgId": (2, "string"),
        "sendtime": (3, "uint64"),
        "errcode": (4, "enum"),
    },
    "MESChatDeliveredAck": {  # CS_MSG_DELIVER_ACK（0x7003）直接用它
        "sFromId": (1, "int64"),
        "sToId": (2, "int64"),
        "sMsgId": (3, "string"),
        "msgTime": (4, "uint64"),
    },
    "CsChat": {  # CS_CHAT（0x7001）
        "chat": (1, "MESChat"),
        "contentType": (2, "enum"),
        "lang": (3, "string"),
        "clientVersion": (4, "string"),
    },
    "CsChatAck": {  # CS_CHAT_ACK（0x7002）
        "ack": (1, "MESChatAck"),
        "seq": (2, "uint64"),
    },
    "CsMsgDeliver": {  # CS_MSG_DELIVER（0x7004）
        "chat": (1, "MESChat"),
        "seq": (2, "uint64"),
        "unread": (3, "uint32"),
        "sysCode": (4, "enum"),
        "contentType": (5, "enum"),
    },
    "CsRead": {  # CS_READ（0x7005）
        "readSeq": (1, "uint64"),
    },
    "CsReadAck": {  # CS_READ_ACK（0x7006）
        "readSeq": (1, "uint64"),
        "unread": (2, "uint32"),
        "errcode": (3, "enum"),
    },
    "CsFocus": {  # CS_FOCUS（0x7007）
        "open": (1, "bool"),
    },
    "CsUnreadDeliver": {  # CS_UNREAD_DELIVER（0x7008）
        "readSeq": (1, "uint64"),
        "unread": (2, "uint32"),
    },
    # ── 混合密文（tea.proto）：会员上行的 MESChat.sContent 是 BContent 序列化 ──
    "BContent": {
        "secretKey": (1, "bytes"),   # RSA 加密后的 TEA 密钥
        "cipherData": (2, "bytes"),  # TEA 加密后的 BMessage
    },
    # 明文消息体。字段号同 channel-job/proto/im.app.msg.proto 的 BMessage，只列文字和三种附件用到的字段。
    # 附件地址、文件密钥都在这里（服务端不参与上传，见《私人助理-附件方案调整》）。
    "BMessage": {
        "contentType": (1, "uint32"),  # 1 文本 2 图片 3 视频 4 语音 11 文件（注意：CsMsgType 里文件是 3、视频是 5）
        "content": (2, "string"),      # 文字；附件的地址也在这里（单聊的写法，BI 和自测都和 url 写同一个地址）
        "duration": (3, "uint32"),     # 语音、视频时长（秒）
        "thumbUrl": (4, "string"),     # 图片二档缩略图地址
        "fileLength": (9, "uint64"),   # 文件大小（KB）
        "MD5": (10, "string"),
        "url": (13, "string"),         # 附件地址（密文对象）
        "logicType": (20, "uint32"),   # 私人助理消息固定为 1
        "width": (21, "uint32"),
        "height": (22, "uint32"),
        "teaKey": (23, "bytes"),       # 附件的文件密钥
        "fileEncryptType": (24, "uint32"),
        "thumbData": (25, "bytes"),    # 图片一档内嵌缩略图（客户端 ≤32KB）
        "imageType": (26, "uint32"),   # 0 普通 1 gif
        "extension": (28, "string"),
        "fielName": (31, "string"),    # 文件名，字段名就是这个拼写
    },
}

# BMessage.contentType（单聊口径）。CsMsgType 到它的映射：1→1、2→2、3→11、4→4、5→3。
# 2026-12-11 照单聊（H5 SDK k2-im 0.3.1、james 方案 iOS 确认）：文件 11（原来写 6）、视频 3
BM_CONTENT_TYPE = {"text": 1, "image": 2, "video": 3, "voice": 4, "file": 11}
# 私人助理消息的 logicType
LOGIC_TYPE_ASSISTANT = 1
# 文件头加密方式（fileEncryptType），照单聊（2026-12-11 查 H5 SDK）：1 不加密、2 只加密文件头 32 字节（SIMPLE）、3 整体加密。
# 原来取 1，H5 会当成不加密。服务端看不到明文、原样透传，测试不依赖具体取值，只和 BI 前端保持一致。
FILE_ENCRYPT_SIMPLE = 2
FILE_HEAD_ENCRYPT_BYTES = 32
# 视频整体加密的 fileEncryptType：照单聊 H5 SDK（k2-im 0.3.1）写 3，和 BI 前端 media/tea.js 的 FileEncrypt 一致
FILE_ENCRYPT_WHOLE = 3

# 私人助理消息在 MESChat.msgType 里的取值。sync-dm-im 的 im.cs.proto 和 assistant-srv 固定为 1001
# （commit ad3f047，2026-12-05）；上行服务端不校验这个值，下行由服务端写死 1001。
# 注意：sync-dm-im 的《客户端开发指南》第 5、7 节仍写 12（暂定），文档和代码未对齐，待确认。
CS_CHAT_MSG_TYPE = 1001
# CsSysCode（assistant_client.proto）：会员能收到的系统提示类别
CS_SYS_CODE = {"CS_SYS_NONE": 0, "CS_SYS_WELCOME": 1, "CS_SYS_END": 2, "CS_SYS_SAVED": 3}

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
    if typ in ("int32", "int64", "uint32", "uint64", "enum"):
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
        if typ in ("int32", "int64", "uint32", "uint64", "enum", "bool", "string", "bytes"):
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
    if typ in ("int32", "int64", "uint32", "uint64", "enum"):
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
            else:  # uint32 / uint64 / enum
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


__all__ = ["encode", "decode", "SCHEMA", "CS_DIRECTION", "CS_SENDER_TYPE", "CS_MSG_TYPE",
           "CS_CHAT_MSG_TYPE", "CS_SYS_CODE", "BM_CONTENT_TYPE", "LOGIC_TYPE_ASSISTANT",
           "FILE_ENCRYPT_SIMPLE", "FILE_HEAD_ENCRYPT_BYTES", "FILE_ENCRYPT_WHOLE"]


# ── 2026-12-09 补：客服已读回执（sync-dm-im c4924d7，james）──
# summary 第 10 个字段：客服已读到的最大 seq（会员维度，跨接待只增不减），会员侧显示双对勾用
SCHEMA["CsSummaryResp"]["peerReadSeq"] = (10, "int64")
# CS_PEER_READ_DELIVER（0x7009）帧体：客服已读位置实际往前推进时推给会员所有在线端
SCHEMA["CsPeerReadDeliver"] = {"readSeq": (1, "uint64")}
