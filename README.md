# sync-dm-test · IM 后端自测工作区

一个 PyCharm 项目容纳**多个服务的独立测试套件**,不依赖前端,直打 HTTP。
打开 **`sync-dm-test` 这个文件夹**为项目根即可分别测各服务。

## 结构

```
sync-dm-test/                 ← 打开这个为 PyCharm 项目根
├── pytest.ini                # 统一配置:pythonpath、testpaths、markers
├── conftest.py               # 根:加载 .env + 注册 markers + 按目录自动打服务标记
├── requirements.txt          # 共享依赖(pytest/requests/python-dotenv)
├── .env.example / .env       # 一个文件管全部服务,按前缀区分(BI_* / DM_API_*)
├── common/                   # 跨服务共享库
│   ├── http_client.py        #   BaseClient + Envelope(bi/dm 信封同构,复用)
│   └── assets.py             #   纯 Python 造 PNG/ZIP(不依赖 Pillow)
├── bi_api_test/              # ✅ bi-admin 贴图包管理套件(32 用例,已就绪)
│   ├── client.py             #   BiAdminClient(继承 BaseClient)
│   ├── conftest.py           #   bi fixtures(client / draft_pack / 载荷工厂)
│   ├── check_conn.py         #   连通+登录自检
│   └── tests/                #   test_00_auth … test_06_tray_icon
├── dm_api_test/              # ✅ dm-api 套件(聊天设置/我的最爱/贴图读/PC 扫码登录)
│   ├── client.py             #   DmApiClient:三层鉴权(AES旁路 Encversion + 签名 + token)
│   ├── scan_login.py         #   扫码共享步骤(注册码/轮询/授权/资料断言)
│   ├── conftest.py           #   dm fixtures(dm_client / authed_client)
│   └── tests/                #   test_00_smoke … test_09_pc_scan_login_write
└── im_test/                  # ✅ dm-im 长连接套件(心情回应,WebSocket)
    ├── frame.py / proto_min.py  #   帧编解码 + 极简 protobuf(不引 protoc)
    ├── client.py             #   ImWsClient:连WS+CM_LOGIN+发回应+收ACK(自反应免好友)
    └── tests/                #   test_00_login … test_01_reaction
```

## 怎么加一个新服务套件(如 dm-im)

1. 新建 `dm_im_test/`(带 `__init__.py`)、`dm_im_test/tests/__init__.py`;
2. `dm_im_test/client.py`:`class DmImClient(BaseClient)`,补登录/鉴权头和接口方法;
3. `dm_im_test/conftest.py`:读该服务的 `.env` 变量,提供 `client` fixture;
4. 在 `pytest.ini` 的 `testpaths` 加 `dm_im_test`,`conftest.py` 的 `_SUITE_MARKERS` 加 `"dm_im_test": "dm_im"`;
5. 写 `dm_im_test/tests/test_*.py`。共享的 HTTP/信封/资产都在 `common/`,不重复造。

## 运行(PyCharm 或命令行)

```
pytest                      # 全部套件
pytest -m bi                # 只跑 bi 套件(靠目录自动标记)
pytest -m dm_api            # 只跑 dm-api 套件
pytest -m im                # 只跑 dm-im 套件(WebSocket + 离线 HTTP,需 IM_* 配置)
pytest im_test/tests/test_17_h5_group_av.py   # 只跑 H5 群音视频 M1–M7(需第二账号 IM_USER_ID2)
pytest dm_api_test/tests/test_08_pc_scan_login.py  # PC 扫码登录只读断言(不授权、不踢线)
pytest dm_api_test/tests/test_09_pc_scan_login_write.py  # 完整授权;会踢掉当前 H5/Web token
pytest bi_api_test/         # 也可直接按目录跑
pytest -m "bi and not write"   # bi 的只读用例(不写库,最安全)
pytest -m "not s3"          # 跳过依赖 S3 的用例
```

**BI 人气热度(v2.27.0)**:打 `admin` 的 `/admin/live/broadcaster/*`。先确认 develop 已部署 **bi-api admin** 且 `app` 库跑过 `20260916_live_display_metrics.sql`。虚拟人数每分钟起伏还要 `live-srv`,只测配置/列表基准时不强制。

```
python bi_api_test/check_conn.py
pytest bi_api_test/tests/test_08_heat_global_read.py \
       bi_api_test/tests/test_09_heat_broadcaster_list.py \
       bi_api_test/tests/test_10_heat_live_list.py \
       bi_api_test/tests/test_11_heat_validate.py -v
pytest bi_api_test/tests/test_12_heat_write.py -v    # 会改全局/主播配置,结束时 restore
```

未跑 SQL 时热度用例会 **skip**,不把 500 当失败。

**C 端展示指标(v2.27.0)**:打网关 `/live/room_list_v3`、`/live/live_room_detail_v2`、`/live/preview/detail`。先确认 develop 已部署 **api-gateway 或 h5-gateway** + **live-srv**,`app` 库跑过 `20260916_live_display_metrics.sql`。H5 前缀没有语聊,`voice_room/detail_v2` 会 skip。

```
pytest dm_api_test/tests/test_10_live_display_read.py \
       dm_api_test/tests/test_11_preview_display.py -v
pytest dm_api_test/tests/test_12_live_display_write.py -v    # 用当前 token 造一场预告再预约,结束时删除;必须是主播号
```

列表为空或未部署时会 **skip**,不把 404/500 当失败。

**直播间分享卡片**:打 `/live/share_cards`。未部署时 skip。写库用例会用当前主播号发一场预告并预约,结束时取消预约并删除预告。

```
pytest dm_api_test/tests/test_13_live_share_cards.py -v
pytest dm_api_test/tests/test_13_live_share_cards.py -v -m "not write"
```

先跑连通自检:`python bi_api_test/check_conn.py`(填完 .env 后)。

## 配置

复制 `.env.example` 为 `.env`,按前缀填对应服务:
- bi:`BI_BASE_URL`; develop 开了图形验证时填 `BI_TOKEN`(浏览器登录后请求头 `X-Chat-admin`),不要指望脚本过滑块。本地未开验证码时仍可用 `BI_USERNAME`(手机号)+`BI_PASSWORD`(MD5);
- dm-api:`DM_API_BASE_URL`、`DM_API_APP_ID`/`DM_API_APP_SECRET`(查库 `sys_apps`)、`DM_API_WIPS`(Encversion 旁路值,跳过 AES)、`DM_API_TOKEN`(live 抓)。

未配置的服务对应套件会整体 **skip**,不报错。

**H5 群音视频(test_17, M1–M7)**:打的是 develop 上的 `signal-srv`。主叫 A 用 `IM_USER_ID`,被叫 B 必须另配 `IM_USER_ID2` / `IM_TOKEN2`,两人同在 `IM_GROUP_ID`。群通话扇出不会发给发起人自己,单账号双连接测不了这条。B 真机请先下线。云主机:

```
pytest im_test/tests/test_17_h5_group_av.py -v
```

M3(Mongo 索引/刷数)在套件里 skip,走发版文档,不在 pytest。

**PC 扫码登录(test_08 / test_09)**:只覆盖服务端契约(注册码 → 授权 → 轮询 token → `/user/info/get` → 可选 IM `CMLogin`),不测原生 PC 画码/扫码解析。
test_08 只读,可反复跑。test_09 才授权,会跨端踢 Web——`DM_API_TOKEN` 若是 H5 会话,测完会 `501`,必须重抓。
建议用 App 端 token,或把 test_09 单独跑。`happy_path` 用当前 token,手机/邮箱/账号密码注册都可以;`register_type=3` 允许 email/mobile 为空。

```
pytest dm_api_test/tests/test_00_smoke.py -v
pytest dm_api_test/tests/test_08_pc_scan_login.py -v
pytest dm_api_test/tests/test_09_pc_scan_login_write.py -v -s
# 邮箱账号: .env 加 DM_API_TOKEN_EMAIL 后再跑上一行,会多测一条
```

**dm-api 三层鉴权说明**:用户接口在网关串了 AES 加密 + 签名 + token 三层。客户端的对付方式:
① 带 `Encversion=<WIPs值>` 头旁路 AES(body 走明文);② 每请求生成 nonce,把 `app_id+sign`
放 query、业务参数放 JSON body,`sign=UPPER(MD5(MD5(app_id)+MD5(appSecret+nonce)))`;③ 带 `token` 头。
先跑 `test_00_smoke`——它按返回 code 告诉你哪层没过(1020/1021=AES、1006/1007=签名、401=token)。

## markers

| marker | 含义 |
|---|---|
| `bi` / `dm_api` / `dm_im` | 服务套件(按目录**自动**打,不用手写装饰器) |
| `write` | 会写库/改状态；具体清理与会话影响见各用例说明 |
| `s3` | 依赖测试环境 S3 |
| `tray_icon` | 需配 `BI_TRAY_ICON_*` 才跑 |

## 环境安装(Windows 云主机,离线)

见随包的 `offline_wheels/安装说明.txt`。要点:
1. 装 Python 3.9~3.12(`python-3.12.8-amd64.exe`,勾 Add to PATH);
2. PyCharm 建 venv 解释器;
3. 离线装依赖:`pip install --no-index --find-links=<离线包目录> -r requirements.txt`。

## Vuln20 / Vuln22 的 dev 安全回归

配置、运行命令、测试数据要求和退群/重入步骤见 [IM 安全回归指南](docs/IM安全回归.md)。
新套件位于 `im_test/tests/security/`，标记为 `im_security`。Vuln21 本版本已回退，不在本次验收范围。

先在 `.env` 填写 `IM_SECURITY_ENV=dev`、实际部署版本、两个专用账号和私密频道。
频道用例只读；登录用例会修改会话、可能踢线，须另设 `IM_SECURITY_ALLOW_LOGIN=1`。
未配置或数据不足会明确 **skip**，401、5xx、网络异常、非法 protobuf 会失败，不能算修复通过。

```bash
# 仅 Vuln22 三个频道入口，覆盖 v1/v2；不登录、不发消息、不回 ACK
python -m pytest im_test/tests/security/test_channel_access.py -v
# Vuln20：分别探测已配置的 WS、TCP 入口
python -m pytest im_test/tests/security/test_login_uid.py -v
```

## Vuln42 / Vuln43 / Vuln47 自测

新增套件复用安全回归的 dev 地址和 A/B 账号，配置与执行顺序见
[42、43、47 自测指南](docs/IM安全回归42-43-47.md)。
42 使用 A/B 都在的独立频道；43 的设备列表只读，踢设备须单独确认；
47 检查手工导出的运行日志，不能用接口成功替代日志验收。
默认不推进频道状态、不踢设备、不同步推送 token；缺配置明确跳过。

## Vuln44 / Vuln45 自测

专用入口与前置条件见 [44、45 自测指南](docs/IM安全回归44-45.md)。
`python -m im_test.run_security_44_45` 只调度这两项，默认没有写许可。
它用新消息验证编辑/撤回归属，用测试 marker 验证密钥同步身份；失败不重发，
跳过和证据不足不算通过。不会补测42/43/47，也不会启用46整改。

## v2.34.0 自测:单聊在线状态、限时消息

准备(值填在 `.env`):

- `IM_USER_ID` / `IM_TOKEN` 是 A,`IM_USER_ID2` / `IM_TOKEN2` 是 B,互为好友。B 的真机 App、PC、H5 先退出。
- `DM_API_TOKEN` 用 A 的 token,`DM_API_PREFIX=/api/v2`(H5 网关没有置顶接口)。
- `IM_TTL_GROUP_ID`、`IM_TTL_CHANNEL_ID`:测试专用的群和社群,A 是群主,B 是普通成员。
- `IM_CLIENT_TYPE=2`、`IM_CLIENT_TYPE_B=0`。

```bash
# 单聊在线状态,约 10 分钟;加 -m "not slow" 约 4 分钟
python -m pytest dm_api_test/tests/test_14_direct_presence.py -v -rs
# 限时消息:设置、发送、保持、旧版本、心情回应
python -m pytest im_test/tests/test_30_ttl_set.py im_test/tests/test_31_ttl_send.py im_test/tests/test_32_ttl_keep.py im_test/tests/test_33_ttl_old_version.py im_test/tests/test_34_ttl_reaction.py -v -rs
# 限时消息:置顶到期
python -m pytest dm_api_test/tests/test_15_ttl_board_top.py -v -rs
# 24 小时后:到期消息是否删除(要先跑过 test_31,且 dev 已执行 ttl-indexes.js)
python -m pytest im_test/tests/test_35_ttl_deleted.py -v -rs
```

没填的配置对应的用例会 skip,`-rs` 会列出原因,skip 不算通过。
