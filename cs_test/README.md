# cs_test · 私人助理（专属客服）一期自测

对应需求：`docs-im/专属客服11-19/02-需求拆分与任务清单.md`，35 条验收。
每条验收与流程的覆盖状态见 [CASES.md](CASES.md)。

## 目录

```
cs_test/
├── README.md               # 本文件
├── CASES.md                # 35 条验收对照、6 条端到端流程、单元清单
├── settings.py             # 环境变量读取
├── client.py               # CsBiClient（客服 BI 接口，含回复、已读、结束）、CsMemberClient（会员 /cs/v1，protobuf）
├── member_codec.py         # 会员侧 protobuf 手写编解码（/cs/v1 消息 + 长连接帧体 + BContent、BMessage）
├── member_crypto.py        # 会员上行密文：TEA + RSA PKCS#1 v1.5（纯 Python，已和 crypto-srv 交叉验证）
├── member_ws.py            # CsWsClient：在 im_test 的 ImWsClient 上加 0x7001～0x7009（0x7009 客服已读回执，2026-12-09 补）
├── conftest.py             # fixtures：bi_client、super_client、anon_client、wrong_secret_client、member_base_url、allow_write、non_agent_client
├── multi_member.py         # 第二个会员、压测会员列表、会话记录轮询、按服务端规则模拟分配（2026-12-09 补）
├── metrics_scrape.py       # 读 assistant-srv 的 /metrics（多实例求和，2026-12-09 补）
├── scripts/
│   ├── start_local_stack.ps1   # 本地拉起 etcd、kafka、assistant-srv、assistant-gateway（幂等）
│   └── load_assign.py          # 分配与自动结束压测（测试环境，CS_ALLOW_WRITE=1 且 CS_ALLOW_LOAD=1 才跑）
└── tests/
    ├── test_01_bi_auth.py        # 未登录、错误内部密钥被拒绝（黑盒）
    ├── test_02_bi_workbench.py   # 工作台读接口 + 配置读取；幂等写需 CS_ALLOW_WRITE=1（黑盒）
    ├── test_03_member_auth.py    # 会员 /cs/v1 未登录 401（黑盒）
    ├── test_04_member_codec.py   # protobuf 编解码，参考字节来自 protoc（离线，无需服务）
    ├── test_05_member_live.py    # 会员 /cs/v1 实际调用，需要会员 token
    ├── test_06_member_ws_codec.py  # 长连接帧体、TEA、RSA、会员密文、CsWsClient 收发（离线，无需服务）
    ├── test_07_member_flow.py    # 会员 ↔ 客服完整往返（文字、图片、文件、语音）+ 超限拒绝 + 版本门控（测试环境，需 CS_ALLOW_WRITE=1）
    ├── test_08_member_attachment_codec.py  # 附件 BMessage 编码（对照 BI 前端）、附件加密规则、上行帧（离线，无需服务）
    ├── test_09_bi_reconnect.py   # 工作台 WS 断线重连后按 seq 补齐（测试环境，需 CS_ALLOW_WRITE=1）
    ├── test_10_unit_repos.py     # 调用 go test / node --test（单元，需 CS_RUN_UNIT=1）
    ├── test_11_config_writes.py  # 客服配置写操作：昵称（含 20 字边界）、解绑守卫、文案、会员侧名称图标，写后还原（需 CS_ALLOW_WRITE=1）
    ├── test_12_user_session_count.py  # 用户详情「客服会话」条数（B-11），和会话记录 total 交叉核对（黑盒，只读）
    ├── test_13_bi_upload_credentials.py  # BI 客服取附件直传凭证（B-12，方案 A）：40001、40301、字段和 no-store，不打印密钥（黑盒，只读）
    ├── test_14_timeout_auto_end.py   # 超时自动结束（F3，验收 13、14）：要等满超时时长，CS_RUN_TIMEOUT=1 才跑
    ├── test_15_two_members_assign.py # 两个会员同时进线，按负载分给客服（验收 7～9；要两个会员、两位在线客服）
    ├── test_16_metrics.py            # assistant-srv 接待监控指标（S-11）：指标在、待接入数和工作台一致（CS_METRICS_URL）
    └── test_17_config_oplogs.py      # 客服配置「最近操作」（B-10）：字段、倒序、limit、40001、40305；写用例改昵称再还原后能查到两条记录
```

## 成功码

私人助理接口返回 `code = 0`（assistant-gateway 的 `CodeOK`），不是其它 BI 接口的 `200`。
所有断言统一用 `cs_test.client.CS_OK`。

## 两种访问方式

| 方式 | 入口 | 鉴权 | 用途 |
|---|---|---|---|
| gateway 直连 | `CS_GATEWAY_BASE_URL`（如 `http://127.0.0.1:3810`），路径 `/cs/admin/v1/*` | 头 `X-Cs-Internal-Token` + `X-Cs-Admin-Id`，超级管理员再加 `X-Cs-Super-Admin: 1` | 本地自测 |
| bi-api 反代 | `CS_BI_BASE_URL` 或 `BI_BASE_URL`，路径 `/admin/cs/admin/v1/*` | 头 `X-Chat-admin`（BI token） | 测试环境 |

两个都配时优先 gateway 直连。bi-api 这一层（反代、内部 `/me` 校验）目前只能在测试环境跑，本地还没有起 bi-api。

## 本地联调（已验证）

1. 启动依赖：MongoDB rs0（27017）、Redis（6379）。
2. 构建二进制（只在 `C:\Users\bryan\tools\cs-local` 下，不改仓库）：
   - `assistant-srv-local.exe`：用 `-modfile` 替换 go-micro 为本地补丁副本（`util/addr/addr.go` 支持 `CS_LOCAL_ADVERTISE`），原因见下方“已知问题”。
   - `assistant-gateway.exe`：`go build -mod=mod`，构建后 `go.sum` 是 gitignore 的，`go.mod` 不变。
3. 启动：`powershell -ExecutionPolicy Bypass -File cs_test\scripts\start_local_stack.ps1`（幂等，已在运行的跳过）。
4. 跑自测：

```
$env:CS_GATEWAY_BASE_URL="http://127.0.0.1:3810"
$env:CS_INTERNAL_TOKEN="cs-local-selftest-internal-token"
$env:CS_ADMIN_ID="1001"          # 客服账号，需先用超级管理员身份绑定
$env:CS_SUPER_ADMIN_ID="1000"
$env:CS_ALLOW_WRITE="1"          # 可选：幂等写
.venv\Scripts\python.exe -m pytest -m cs
```

绑定客服（超级管理员）：`POST /cs/admin/v1/config/agents`，头 `X-Cs-Super-Admin: 1`，JSON 体 `{"adminId":1001,"nicknames":{"zh-CN":"...","en":"..."},"capacity":5}`。注意 Windows PowerShell 的 `Set-Content -Encoding UTF8` 会写 BOM，导致 JSON 解析失败，写文件时要去掉 BOM。

## 环境变量

| 变量 | 用途 | 缺省 |
|---|---|---|
| `CS_GATEWAY_BASE_URL` | assistant-gateway 直连地址 | 没有则走 bi-api |
| `CS_INTERNAL_TOKEN` | 与 gateway 的 `admin.internalToken` 相同 | gateway 模式必填 |
| `CS_ADMIN_ID` | 客服 BI 账号 ID | gateway 模式必填 |
| `CS_SUPER_ADMIN_ID` | 超级管理员 ID（读配置） | 同 `CS_ADMIN_ID` |
| `CS_BI_BASE_URL` / `BI_BASE_URL` | bi-admin 地址 | bi 模式用 |
| `BI_TOKEN` | 客服 BI token（X-Chat-admin） | bi 模式必填 |
| `CS_MEMBER_HTTP_BASE_URL` | http-gateway 地址 | 取 `IM_HTTP_BASE_URL`，都没有则会员用例 skip |
| `CS_MEMBER_TOKEN` / `CS_MEMBER_USER_ID` | 会员登录态（Authorization: token:userId） | 取 `IM_TOKEN` / `IM_USER_ID` |
| `CS_MEMBER_WS_URL` | im-gateway 的 WS 地址（test_07） | 取 `IM_WS_URL` |
| `CS_MEMBER_CLIENT_TYPE` | test_07 会员连接的端类型 | `2`（H5，不受版本门控） |
| `CS_MEMBER_APP_VERSION` / `CS_MEMBER_CHANNEL_TYPE` | test_07 登录带的版本号、渠道 | `IM_NEW_APP_VERSION` 或 `9.9.9` / 不上报 |
| `CS_FLOW_TIMEOUT` | test_07 等下行的秒数 | `10` |
| `CS_OVERSIZE_BYTES` | test_07 附件超限用例里超大字段的字节数，要大于 `cs.limit.text_cipher_bytes + thumb_bytes` | `160000`（服务端默认合计 81920） |
| `CS_ALLOW_WRITE` | 设为 `1` 才执行写操作 | 关闭 |
| `CS_RUN_UNIT` | 设为 `1` 才执行单元自测 | 关闭 |
| `CS_IM_REPO` / `CS_BI_WEB_REPO` / `CS_BI_API_REPO` | 本地仓库路径 | sync-dm-test 的同级目录 |
| `CS_NODE_BIN` | node 可执行文件 | PATH 里的 node |
| `CS_TEST_MONGO_URI`、`CS_TEST_REDIS_ADDR` | assistant-srv biz/store 单元测试 | 没有则跳过这两个包 |
| `CS_MEMBER2_TOKEN` / `CS_MEMBER2_USER_ID` | 第二个会员（test_15） | 取 im_test 的 `IM_TOKEN2` / `IM_USER_ID2` |
| `CS_RUN_TIMEOUT` | 设为 `1` 才跑 test_14（要等满超时时长） | 关闭 |
| `CS_SESSION_TIMEOUT_SEC` / `CS_TIMEOUT_SCAN_SEC` | 测试环境 assistant-job 的 `session_timeout`、`timeout_scan_interval`（秒，test_14） | `600` / `30` |
| `CS_METRICS_URL` | assistant-srv 的 `/metrics`（`PROMETHEUS_PORT` 端口），多个实例逗号分隔（test_14/15/16、压测）。Pod 在集群外访问不到时，也可以填 Prometheus 的 `/federate?match[]=...` 或 `/api/v1/query?query=...` 地址（见下方运行示例） | 没有则跳过指标核对 |
| `CS_METRICS_LAG_SEC` | 核对计数增量时最多等几秒（经过 Prometheus 读要等一个抓取周期） | 经过 Prometheus 默认 90，直读 Pod 为 0 |
| `CS_ALLOW_LOAD` | 设为 `1` 才允许跑压测脚本（还要 `CS_ALLOW_WRITE=1`） | 关闭 |
| `CS_LOAD_MEMBERS_FILE` | 压测会员列表，每行「userId token」 | 无 |

敏感值（token、密钥）只放 `.env` 或环境变量，不要写进代码。本地 `internalToken` 只是联调用的占位值。

## 运行

在 `sync-dm-test` 根目录执行（使用项目自带的 `.venv`）：

```
.venv\Scripts\python.exe -m pytest -m cs                       # 黑盒 + 离线编解码；没配环境变量时黑盒 skip
.venv\Scripts\python.exe -m pytest cs_test/tests/test_04_member_codec.py   # 只跑离线编解码，不需要任何服务
$env:CS_RUN_UNIT="1"; .venv\Scripts\python.exe -m pytest -m cs_unit        # 单元自测
```

macOS / Linux 把 `.venv\Scripts\python.exe` 换成 `.venv/bin/python`，环境变量写在命令前面，例如：

```
CS_RUN_UNIT=1 CS_TEST_MONGO_URI='mongodb://127.0.0.1:27118/?replicaSet=rsconv' CS_TEST_REDIS_ADDR=127.0.0.1:6399 \
  .venv/bin/python -m pytest cs_test/tests/test_10_unit_repos.py
```

### 测试环境跑会员完整往返（test_07）

前置：develop 已部署（im-gateway、http-gateway、assistant-srv、assistant-gateway；bi 模式还要 bi-api），
`.env` 里 im_test 的 `IM_WS_URL`、`IM_HTTP_BASE_URL`、`IM_TOKEN`、`IM_USER_ID` 已填，
客服账号在线（status=1）且没满。然后：

```
CS_ALLOW_WRITE=1 .venv/bin/python -m pytest cs_test/tests/test_07_member_flow.py -v
```

会员会发几条带 `[cs-selftest]` 前缀的文字，用例结束时把自己开的接待结束掉。会话进了待接入或分给了别的客服时 skip。

## 约定

- 黑盒用例只读为主，写操作必须带 `cs_write` 标记并检查 `CS_ALLOW_WRITE`。
- 没有配置环境变量的用例会 skip，不会失败。
- 单元自测调用各仓库已有的 `_test.go` / `.test.js`，本仓库不重复实现。
- 会员侧编解码的正确性以 protoc 的输出为准（`test_04` 里的参考字节）。

## 已知问题

- **本机 VPN 网卡导致服务间不通**：go-micro 把服务注册为 `10.0.0.12`（`sgvpn` 网卡地址），本机对这个地址的连接超时。`CS_LOCAL_ADVERTISE=127.0.0.1` 让 assistant-srv 注册回环地址后解决。不要在仓库里改 go-micro。
- **Kafka 必须有**：内部分发固定走 Kafka（sync-dm-im `b90c78b` 起没有 `cs.dispatch.mode`），assistant-srv 启动时无条件订阅 `go.micro.topic.assistant.dispatch`。
- **Windows 上 Kafka 的 .bat 脚本会报“输入行太长”**：改用 `java -cp "libs\*" kafka.Kafka server.properties` 启动。
- **会员 /cs/v1 和长连接都需要 identify 服务校验 token**，本地没有这套用户体系，所以 test_03、test_05、test_07 只能在测试环境跑（会员配置可直接复用 im_test 的 `IM_*`）。
- **health 端口 6061 冲突**只是日志告警，不影响 RPC。

## 2026-12-09 补：超时、多会员分配、监控指标、压测

dev 部署 sync-dm-im develop `064985a` 之后（assistant-srv 要设 `PROMETHEUS_PORT`）：

```
# 两个会员同时进线（.env 里要有 IM_TOKEN2 / IM_USER_ID2；至少两位客服在线且没满、待接入为空）
CS_ALLOW_WRITE=1 .venv/bin/python -m pytest cs_test/tests/test_15_two_members_assign.py -v

# 监控指标（只读）
CS_METRICS_URL=http://<assistant-srv>:<PROMETHEUS_PORT>/metrics .venv/bin/python -m pytest cs_test/tests/test_16_metrics.py -v
# Pod 访问不到时经过 Prometheus 读（二选一；样本会多出 job、pod 等抓取标签，测试会自动去掉）
CS_METRICS_URL='https://<prometheus>/federate?match[]={job="dev/im-assistant-srv"}' \
  .venv/bin/python -m pytest cs_test/tests/test_16_metrics.py -v
CS_METRICS_URL='https://<prometheus>/api/v1/query?query={job="dev/im-assistant-srv",__name__=~"assistant_.*"}' \
  .venv/bin/python -m pytest cs_test/tests/test_16_metrics.py -v

# 超时自动结束：先把测试环境 assistant-job 的 session_timeout 和 assistant-srv 的 cs.session.timeout 调成一样的短值（例如 1m）
CS_ALLOW_WRITE=1 CS_RUN_TIMEOUT=1 CS_SESSION_TIMEOUT_SEC=60 CS_TIMEOUT_SCAN_SEC=30 \
  .venv/bin/python -m pytest cs_test/tests/test_14_timeout_auto_end.py -v

# 压测：members.txt 每行「userId token」，会员数就是同时进线数；不填 --timeout-sec 时最后把这批接待结束掉
CS_ALLOW_WRITE=1 CS_ALLOW_LOAD=1 .venv/bin/python cs_test/scripts/load_assign.py --members-file members.txt
CS_ALLOW_WRITE=1 CS_ALLOW_LOAD=1 .venv/bin/python cs_test/scripts/load_assign.py --members-file members.txt --timeout-sec 60
```

- test_15、压测脚本在 gateway 模式下能代任何客服结束接待来收尾；bi 模式只能结束 `BI_TOKEN` 本人的，其余等超时。
- 压测输出一段 JSON：ACK 延迟、等待接入时长（p50/p95/max）、分到和待接入的条数、收尾或超时结果、指标变化，
  以及不变量检查（每个会员只有一条未结束接待、客服不超上限、分到条数、先进先出）。不含 token 和消息内容。
- 这几条用例和压测脚本都用内存里的假后端（按 assistant-srv 的分配、结束、超时规则模拟）演练过，
  也故意把假后端的分配规则、超时结束方式改错，确认用例会失败；还没在 dev 跑。

## 2026-12-10 补：客服配置「最近操作」（B-10）

dev 部署 sync-dm-im develop `d1b5d84` 或之后（含 `0c91258`）：

```
# 只读：字段和取值范围、按时间倒序、limit、非法 limit 40001、未登录被拒、非超级管理员 40305
.venv/bin/python -m pytest cs_test/tests/test_17_config_oplogs.py -v

# 加写用例：改当前客服的英文昵称再还原，最近操作里应多出两条「修改昵称或上限」
CS_ALLOW_WRITE=1 .venv/bin/python -m pytest cs_test/tests/test_17_config_oplogs.py -v
```

- 超级管理员：gateway 模式用 `CS_SUPER_ADMIN_ID`（缺省同 `CS_ADMIN_ID`）；bi 模式 `BI_TOKEN` 的账号要是超级管理员。
- 40305 用例在 bi 模式借用 `CS_NON_AGENT_BI_TOKEN`，没配或这个账号恰好是超级管理员时跳过。
- 该环境还没有任何操作日志时，`test_oplogs_default_list` 跳过；先跑一次写用例再跑。

## 2026-12-11 补：视频（BI 也能发）

dev 部署含视频改动的 sync-dm-im（assistant-srv 视频按图片同档上限、assistant-gateway 回复放行视频、凭证加 `video`）后：

```
# 会员发视频、客服回复视频、超限被拒（ATTACH_KINDS 里多了 video）
.venv/bin/python -m pytest cs_test/tests/test_07_member_flow.py -v -k video

# 视频凭证：运维配了 upload.buckets.video 才有，没配 50301 跳过
.venv/bin/python -m pytest cs_test/tests/test_13_bi_upload_credentials.py -v -k video
```

格式和取值见 CASES.md 5.14。

## 2026-12-17 dev 测试轮次

验证 12-16 一期代码审计修复的 dev 自动化步骤、失败判读和报告格式见 [DEV_RUN_20261217.md](DEV_RUN_20261217.md)。

## 2026-12-18 全链路补充用例

`test_18`～`test_22` 的说明见 CASES.md 5.17，给 dev 上 Cursor 的跑法见 [DEV_RUN_20261218.md](DEV_RUN_20261218.md)。
