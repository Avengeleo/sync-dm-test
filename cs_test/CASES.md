# 私人助理（专属客服）一期 · 流程与自测用例

依据：`docs-im/专属客服11-19/02-需求拆分与任务清单.md` 第 5 节的 35 条验收，以及第 2 节的任务编号。

状态说明：
- **自动（本地）**：已在本地 gateway + assistant-srv 上跑通
- **自动（离线）**：不需要服务，只依赖固定参考字节或仓库里的单元测试
- **自动（需环境）**：代码已写好，需要会员 token 或测试环境才能执行
- **dev 已跑通**：已在 dev 测试环境用真实账号跑通，括号里写用例和日期，记录见第 5 节
- **单元已覆盖**：仓库里的测试已按验收编号逐条断言，经 `test_10_unit_repos.py` 调用（Mongo、Redis 用例需 `CS_TEST_MONGO_URI`、`CS_TEST_REDIS_ADDR`）
- **候选单元**：仓库里已有相关 `_test.go` / `.test.js`，尚未逐条核对覆盖，需要补断言
- **待补**：还没有自动化
- **手工**：客户端（App、H5）或 UI 行为，只能人工核对

`acceptance_test.go` 指 `sync-dm-im/assistant-srv/biz/acceptance_test.go`，每个用例的注释写了对应的验收编号。

## 1. 验收条目对照

| 验收 # | 内容 | 任务 | 自测层 | 对应位置 | 状态 |
|---|---|---|---|---|---|
| 1、33、34 | 官方分类，客服号与私人助理分开 | A-1 | 客户端 | 手工（App） | 手工 |
| 2 | H5 未登录 | A-6 | 服务端 + 客户端 | `test_03_member_auth.py`（/cs/v1 未登录 401） | dev 已跑通（`test_03`，2026-12-05）/ 手工（H5 提示） |
| 3 | 只打开不建会话 | S-2 | 单元 + 黑盒 | `acceptance_test.go` 的 `TestAcceptNoSessionWithoutSend`；`test_05`：summary 只读，两次调用 readSeq、unread 不变 | 单元已覆盖 / dev 已跑通（`test_05`，2026-12-07） |
| 4、5 | 四种消息双向收发、超限拦截、坐席名固定 | S-2、S-5、S-9、A-3、F-4 | 黑盒 + 离线 + 单元 | 文字：`test_07` 会员发（真密文）→ 客服解出明文 → 客服回复 → 会员收到 0x7004；图片、文件、语音：`test_07` 的 `test_attachment_round_trip`（会员发 → 客服时间线原样解出 → 客服回复 → 会员收到密文、历史类型一致）、`test_member_oversized_attachment_rejected`（超限拒绝 41302 / 40001）；上行帧和密文格式：`test_06`；附件 BMessage 编码和加密规则：`test_08`；超限拦截候选 `biz/send_test.go` | dev 已跑通（文字、图片、文件、语音，`test_07`，2026-12-07；附件消息体未真传对象存储，见 5.8）/ 自动（离线）|
| 6 | App、H5 历史一致，未读按账号，只有一条未结束接待 | S-6、S-7 | 黑盒 + 单元 | `test_05`：msg_by_seq 升序（契约 R1）、maxSeq ≥ minSeq；`test_07`：重复 clientMsgId 返回原 seq、下行带未读、已读后 readSeq 前移；客服已读回执 `test_agent_read_receipt_0x7009`（0x7009、summary 的 `peerReadSeq`，2026-12-09 补）；客服已读超出会话范围被夹回 `test_agent_read_clamped_to_session`（进行中、已结束两种接待，2026-12-17 补）；`test_04`：0x7009 帧体和 `peerReadSeq` 的 protoc 参考字节；候选 `assistant-srv/store/query_test.go` | dev 已跑通（`test_05`、`test_07`，2026-12-07）/ 候选单元 / 已读回执 dev 已跑通（2026-12-09，见 5.12） |
| 7～11 | 分配、待接入、上下线 | S-3、B-5 | 单元 + 黑盒（本地） | `acceptance_test.go`：`TestAcceptOnlyOneOnline`（7）、`TestAcceptTieGoesToEarlierBound`（8）、`TestAcceptFullAndOthersOffline`、`TestAcceptRefillTriggers`（9）、`TestAcceptOfflineRules`（10、11）；`test_02`：me、serving、pending、status 幂等写；`test_15`：两个会员同时进线，按开始时的负载算出该分给谁，核对实际分配、不超上限（2026-12-09 补）；压测 `scripts/load_assign.py` | 单元已覆盖 / 自动（本地）/ dev 已核对读接口与状态幂等写（第 5 节）/ `test_15` 和压测还没在 dev 跑 |
| 12 | 没有转接 | F-3 | 前端单元 | 候选 `sync-bi-web/.../CsConsole/__tests__/logic.test.js` | 候选单元 |
| 13、14 | 结束后新开接待；连续 10 分钟无消息自动结束 | S-4 | 单元 + 黑盒 | `acceptance_test.go`：`TestAcceptEndThenSendCreatesNewSession`（13）、`TestAcceptTimeoutDistinguishedFromManual`（14）；`assistant-job/job/timeout_test.go`（超时扫描）；`test_07` 第 6、7 步（客服结束后会员再发进新接待）；`test_14`：等满超时，会话记录 endReason=2、结束语、再发进新接待（2026-12-09 补） | 单元已覆盖 / dev 已跑通（`test_07`，13，2026-12-07）/ `test_14` 要在测试环境调短超时后跑，还没跑 |
| 15、16、22 | 角色判断、绑定、校验 | B-1、B-3 | 黑盒（本地） | `test_01`（未登录、错误密钥拒绝）；`test_02`（配置读取）；`test_11`（昵称和上限校验、编辑后还原、解绑拒绝、昵称 20 字边界 `test_nickname_limit_twenty_chars`）；真正的绑定、解绑成功不做（见 5.11） | 自动（本地，读）/ dev 已跑通（`test_11`，2026-12-08，见 5.11）；20 字边界 dev 已跑通（2026-12-09，见 5.12） |
| 17、18、30 | 会话记录字段、用户详情跳转、无导出 | B-9、B-11、F-6、F-7 | 黑盒 + 手工 | `test_02`：records 的 sessions 与 total；`test_12`：用户详情「客服会话」条数（B-11），和 records 按同一 userId 的 total 交叉核对；导出与跳转手工 | 自动（本地）/ dev 已核对 records 接口与页面（第 5 节）/ `test_12` dev 已跑通（2026-12-09；「非客服也能查」待配非客服 token，见 5.12）/ 手工 |
| 19、20、21 | 解密查看、库内只有密文、附件地址鉴权 | P0-1、S-9、B-12、F-5 | 离线 + 黑盒 + 单元 + 手工 | `test_04`：CsCipher 三字段原样保留；`test_06`：会员密文按 crypto-srv 的步骤解开（已和 Go 实现交叉验证）；`test_07`：客服时间线解出的明文和会员发的一致；附件同样原样解出，下行和历史里的密文不含明文地址、文件密钥；候选 `crypto-srv/handler/cs_stored_test.go` | 自动（离线）/ dev 已跑通（文字和三种附件，`test_07`，2026-12-07）/ 手工（库内密文）。21（附件地址鉴权）：会员侧没有服务端附件接口；BI 侧取上传凭证的接口只给已绑定客服（方案 A，2026-12-08），由 `test_13` 覆盖（非客服 40301、kind 校验、凭证字段和 no-store）。2026-12-09 dev：kind 校验、未登录被拒通过；非客服 40301 待配 token、三种凭证返回 50301 跳过（upload 未配，O-1、O-2），见 5.12 和 F5 |
| 23、35 | 用户端名称、标题、不展示接入记录 | A-2、S-6 | 客户端 | 手工 | 手工 |
| 24～27 | 工作台布局、版本号、更早接待、只有进行中和待接入 | B-6、S-10、F-3 | 黑盒 + 前端单元 + 手工 | `test_02`：serving、pending、records；候选 `csCenter.test.js`；布局手工 | 自动（本地）/ dev 已核对工作台弹窗与 WS（第 5 节）/ 候选单元 / 手工 |
| 28、29 | 欢迎语、结束语多语言回退 | B-4、S-2、S-4 | 单元 + 黑盒 | 候选 `assistant-srv/conf` 与 biz；`csCenter/__tests__/mapping.test.js`（需核对回退逻辑）；`test_07` 断言会员收到结束语（sysCode=2） | 候选单元 / dev 已跑通（`test_07`，2026-12-07；dev 需先配置简中结束语，见第 5.6 节） |
| 31 | 后台录音 | F-4 | 手工 | 手工 | 手工 |
| 32 | 顶部图标未读与提示音（弹窗开着这条时不响） | B-8、F-2 | 前端单元 + 手工 | 候选 `CsConsole/__tests__/logic.test.js`；提示音手工 | 候选单元 / 手工 |
| — | 下行版本门控（2026-12-14 起：超签和通配 2.32.0，上架 1.5.6，H5 不门控） | 门控 | 单元 + 黑盒 | `im-common/gate/assistant_cmd_test.go`、`im-gateway/handler/mq` 的私人助理用例；`test_07` 的 `test_app_gate_boundaries_0x7004`（H5 收到；超签 2.31.9 收不到、2.32.0 收到；上架 1.5.5 收不到、1.5.6 收到）和 `test_app_gate_peer_read_0x7009`（0x7009 超签两侧） | 单元已覆盖 / 黑盒 2026-12-16 按新门槛重写，dev 待跑 |

## 2. 端到端流程（流程自测）

每条流程都要求：前置 → 步骤 → 预期 → 自动化状态。

### F1 会员首次发消息（对应 3、4、6、13）
- 前置：会员账号、客服在线 1 人、上限 ≥1
- 步骤：
  1. 会员只打开私人助理页 → 不建会话（`test_05` 已覆盖 summary 只读；单元 `TestAcceptNoSessionWithoutSend`）
  2. 会员发第一条文字 → ACK 带 seq，新建接待，写欢迎语（后台配了才写），触发分配（`test_07`）
  3. 分配给在线客服 → 客服工作台出现进行中会话，时间线解出的明文和会员发的一致（`test_07`）
  4. 客服回复 → 会员收到下行 0x7004 并回 0x7003（`test_07`）
  5. 会员已读上报 → readSeq 前移（`test_07`）
  6. 客服结束接待 → 会员收到结束语（后台配了才写，dev 上 12-07 已配）；会员再发消息 → 新建接待（`test_07`）
- 预期：同一时间只有一条未结束接待；历史按 seq 连续
- 状态：dev 已跑通（`test_07`，`CS_ALLOW_WRITE=1`，客服在线且未满，2026-12-07）。文字和图片、文件、语音的往返都已覆盖（附件见 F5）。会员发零补齐密文被拒（`CS_CHAT_ACK` 40001、不落库）于 2026-12-08 在 dev 跑通（5.9）

### F2 客服上下线与补分配（对应 7～11）
- 步骤：客服 A 上线 → 待接入有人则分配 → 名下有进行中时点离线被拒绝（40901），状态保持在线，会话不转移（2026-12-09 起，此前是「申请离线」）→ 结束后再点离线才离线 → 上限调高时在线客服补分配
- 状态：单元已覆盖（`acceptance_test.go`，含多实例并发分配）；黑盒只做上下线幂等写（`test_02`，需 `CS_ALLOW_WRITE=1`）。dev 上已手工核对读接口、状态幂等写和在线/离线切换（第 5 节）
- 2026-12-09 补：`test_15_two_members_assign.py`（两个会员同时进线，按负载分配）和压测 `scripts/load_assign.py`（一批会员同时进线：分到条数、等待接入时长、不超上限、先进先出、每人一条未结束接待）。都在假后端上演练过，还没在 dev 跑

### F3 超时自动结束（对应 13、14）
- 步骤：双方连续 10 分钟无新消息 → 进行中和待接入都自动结束 → 写结束语 → 操作日志记「超时」
- 状态：单元已覆盖（`TestAcceptTimeoutDistinguishedFromManual`、`assistant-job/job/timeout_test.go`）。黑盒 `test_14_timeout_auto_end.py` 已写（2026-12-09）：会员发一条后双方不说话，等超时时长 + 一个扫描周期，核对会话记录 endReason=2、不记客服、空闲时长不短于超时、会员历史有结束语，再发进新接待；配了 `CS_METRICS_URL` 时核对 `assistant_session_end_total{reason="timeout"}` 增加。要先把测试环境 assistant-job 的 `session_timeout` 和 assistant-srv 的 `cs.session.timeout` 调成一样的短值（例如 `1m`），再设 `CS_RUN_TIMEOUT=1`、`CS_SESSION_TIMEOUT_SEC` 跑。压测脚本的 `--timeout-sec` 也能批量核对超时结束

### F4 BI 断线重连补齐（对应 24～27）
- 步骤：客服工作台连接中断 → 期间会员发消息 → 重连 → 经 assistant-gateway 按 seq 补齐，不重复、不丢
- 状态：dev 已跑通（`test_09_bi_reconnect.py`，2026-12-08，见 5.10）。服务端不重放历史（`assistant-gateway/service/agent_ws.go`），断线期间的消息只能靠 HTTP 补齐，用例按前端「往更新补齐」的口径（`timeline` + `beforeSeq`，直到翻过本地位置）验证。前端连接层和 `seqSync` 的单元覆盖见 `sync-bi-web` 的 `connection.test.js`、`store.test.js`（候选，未逐条核对）

### F5 附件（对应 19、20、21）
- 方案：2026-12-01 起附件沿用单聊的 S3 直传（《私人助理-附件方案调整》）。**服务端不参与上传**，没有 `fileId`、没有 `/cs/v1/file/url`，`CS_CHAT` 帧上只有 `contentType`；地址、`teaKey`、文件名、大小都在加密的 `BMessage` 里。所以服务端能测的只有：正文存储和转发、类型标记、大小上限、密文。
- 步骤（`test_07`，每种附件各一遍）：会员发附件（重发同一 `clientMsgId` 得到同一 seq）→ 客服时间线里类型对、解出的 `BMessage` 字段原样一致 → 客服回复同类型附件 → 会员收到 0x7004，`contentType` 对、发送方是私人助理、正文是密文且不含明文地址和文件密钥 → 会员历史 `by_seq` 里类型对、只有密文 → 客服回复超限被拒（图片 41302，文件和语音 40001）、不落库；另有会员侧超限被拒（`CS_CHAT_ACK` 带业务码，无 seq）
- 离线（`test_08`）：`BMessage` 附件字段的编码和 BI 前端（protobufjs）逐字节一致；图片、语音整体 TEA、文件只加密头 32 字节、长度不变；上行帧 `contentType` 为 `CsMsgType`（文件为 3），明文里文件是 11（2026-12-11 照单聊由 6 改为 11）
- 状态：dev 已跑通（2026-12-07，见 5.8）。**没有真的上传对象存储**：上传凭证由业务服务器发放，消息体里的地址指向 `cs-selftest.invalid`。客户端和 BI 的真实 S3 直传、下载解密、BI 浏览器取凭证，需要在客户端、BI 前端联调时手工验证。验收 21 的「附件地址鉴权」在新方案下没有服务端接口可测，访问控制取决于桶的权限（方案调整文档第 3.5 节、第 4 节）
- 2026-12-09 补充（BI 侧，方案 A）：BI 不再复用 BI 自己的 S3 凭证，改由 assistant-gateway 的 `POST /cs/admin/v1/file/credentials` 签发 Cognito 临时凭证，直传会员用的同一个桶（单次 PUT，不分片）。这个接口只给已绑定客服，其它账号返回 40301。已合 develop：sync-dm-im `754d2bf`、sync-bi-web `b70ee3ff`。dev 上的真实往返要等运维配置（Cognito 角色、桶 CORS）和客户端确认（TEA 算法、`contentType`），清单见 sync-dm-im 的 `docs/2026-12-08-私人助理-附件联调待办（运维配置与客户端确认）.md`。凭证接口的用例是 `test_13_bi_upload_credentials.py`（2026-12-09 补）：kind 不合法 40001、未登录被拒、非客服 40301、客服拿到的凭证字段齐全，expiration 约 1 小时后，keyPrefix 以 / 结尾，响应头 `Cache-Control: no-store`。返回体里有临时密钥，用例只断言字段在不在，断言信息里只有字段名。环境没配 `upload` 段（待办 O-1、O-2）时返回 50301，客服的 3 条用例跳过

### F6 客服配置（对应 15、16、22、28、29）
- 步骤：绑定客服（只能选没有客服角色的账号）→ 编辑五语种昵称 → 解绑前校验无进行中接待 → 改欢迎语、结束语 → 查看最近操作
- 状态：读配置已自动（`test_02`，本地）。写操作由 `test_11_config_writes.py` 覆盖（2026-12-08，见 5.11）：昵称和上限的校验拒绝、昵称编辑后还原、解绑拒绝 40902 已跑通（有进行中会话时，`test_unbind_blocked_while_serving_40902`），40903 待定（需要组长状态，见 5.11）、不存在的客服、欢迎语和结束语校验、会员侧名称和图标校验、原样回写幂等。真正的绑定、解绑成功和 40903 保持跳过，F6 以现有覆盖收尾（决定见 5.11）。「最近操作」缺查询接口，现在无法验收（见第 4 节）。2026-12-10：接口已补（sync-dm-im `0c91258`），用例 `test_17_config_oplogs.py`，见 5.13
- 2026-12-09 新增 `test_nickname_limit_twenty_chars`：简中 20 字能保存，21 字（简中、英文各一次）被拒 42203 且不改数据，结束时还原昵称。要等 dev 部署 sync-dm-im `3e704cd`（服务端昵称上限 32 → 20）后才会通过；没部署时 21 字会被接受、用例失败，但会在 `finally` 里还原

## 3. 单元自测清单（由 `test_10_unit_repos.py` 调用）

| 仓库 | 包 / 文件 | 说明 |
|---|---|---|
| sync-dm-im | `crypto-srv/handler/...` | 统一 TEA 转换、CsStoredToPlain / CsPlainToStored、CsToStored / CsStoredToUser |
| sync-dm-im | `http-gateway/handler/...` | /cs/v1 的鉴权、mute、msg/by_seq |
| sync-dm-im | `assistant-gateway/handler/...` | BI 登录、WS 登录、明文转换 |
| sync-dm-im | `assistant-srv/cryptoclient/...`、`assistant-srv/conf/...` | 公钥缓存、配置默认值 |
| sync-dm-im | `assistant-job/job/...` | 超时扫描、补分配；Mongo 用例没配 `CS_TEST_MONGO_URI` 时自己跳过 |
| sync-dm-im | `im-common/gate/...` | 下行门槛（超签和通配 2.32.0、上架 1.5.6、H5 豁免） |
| sync-dm-im | `im-gateway/handler/im/...`、`im-gateway/handler/mq/...` | 会员上行解析和回包；下行门控和转发 |
| sync-dm-im | `assistant-srv/biz/...`、`assistant-srv/store/...` | 需要 `CS_TEST_MONGO_URI`、`CS_TEST_REDIS_ADDR`，未配则跳过；`acceptance_test.go` 按验收 3、7～11、13、14 逐条断言 |
| sync-bi-web | `src/views/csCenter/__tests__/*.test.js` | 映射函数 |
| sync-bi-web | `src/components/CsConsole/**/__tests__/*.test.js` | 连接层、消息、httpService、逻辑 |
| sync-bi-api | `admin/handler/cs_proxy/...` | 反代、内部 /me 校验；需检出含该目录的分支（develop 已有） |

仓库路径缺省取 sync-dm-test 的同级目录，可用 `CS_IM_REPO`、`CS_BI_WEB_REPO`、`CS_BI_API_REPO` 覆盖。

## 4. 已知缺口（2026-12-09 按各仓库 develop 核对）

### 4.1 代码已合 develop，等 dev 部署后验收

> 2026-12-09 dev 回归（5.12）：B-11 和昵称 20 字已跑通，下面这两条验收完成；BI 附件仍等运维配置。

- **用户详情的「客服会话」条数（B-11，验收 18）。**
  - sync-dm-im `3e704cd`（develop `136a7b9`）：assistant-srv 新增 `UserSessionCount`，assistant-gateway 新增 `GET /cs/admin/v1/users/{userId}/session_count`。只要求 BI 登录、不要求是客服，bi-api 现有反代已覆盖。
  - sync-bi-web `7d797aaf`（develop `bffddf93`）：用户详情页读这个接口，失败时显示「-」。
  - 用例是 `test_12_user_session_count.py`，dev 部署前会 404 失败。
  - dev 部署顺序：先发 assistant-srv，再发 assistant-gateway 和 bi-web。proto 只新增 RPC 和消息，其它服务不用重发。
- **客服昵称上限改为 20 字（B-3，验收 22）。** 同一提交把服务端的 `maxNicknameRunes` 从 32 改为 20，和需求、bi-web 一致。
  - `test_11` 的 33 字用例在新旧上限下都被拒。
  - 新增的 20、21 字边界用例部署后才会通过。
  - 5.1、5.11 里写的「32 字」是当时的记录，不改。
- **BI 附件收发（F-4、F-5，验收 4、5、19、21、31）。** 见 F5 的 2026-12-09 补充。代码已合 develop，dev 上的真实往返要等运维配置和客户端确认。

### 4.2 功能没做完或口径未定

- ~~**「最近操作」没有查询接口（B-10）。**~~ 2026-12-09 已补：assistant-srv `Oplogs` RPC、assistant-gateway `GET /config/oplogs`（sync-dm-im `0c91258`），bi-web 客服配置页已接（`7b90c99f`）；用例见 5.13。以下是补之前的情况：assistant-srv 会写操作日志：分配、结束（含超时）、改文案、上下线、绑定和解绑都有写入。但没有查询 RPC，assistant-gateway 没有对应路由，bi-web 也没接（`csCenter/source/index.js` 里有注释说明）。F6 的最后一步现在无法验收。
- **会话记录不能按昵称筛选。** B-9 的筛选项写的是「用户」，现在只能填用户 ID 或金刚号（金刚号先换成 ID），不能按昵称。要不要支持昵称以原型为准，验收 17 之前确认。

### 4.3 上线前要处理

- **欢迎语、结束语没有默认文案。** 后台没配时服务端不写（`assistant-srv/biz/send.go` 的 `welcomeDoc`、`end.go` 的 `endPrompt`），会员收不到，也不报错。stg、生产上线前要先在 BI 配好简中欢迎语和结束语，见 5.6 问题 1。
- **会员侧名称和图标在 dev 未配简体中文。** 2026-12-08 `GET /config/client_profile` 返回 `names={}`。保存时要求简中，所以这个状态不能原样回写（`test_11` 对应用例跳过）。上线前要先在 BI 配好会员侧名称和图标，和欢迎语、结束语一样，后台不配就不生效（见 5.6 问题 1）。

### 4.4 还没有自动化或还没跑过

- 会员侧黑盒（`test_03`、`test_05`、`test_07`）要连测试环境的 http-gateway 和 im-gateway，本地没有 identify 服务，只能在测试环境跑。会员配置可直接复用 im_test 的 `IM_WS_URL`、`IM_HTTP_BASE_URL`、`IM_TOKEN`、`IM_USER_ID`。
- 附件（图片、文件、语音）：`test_07` 已覆盖服务端的存储、转发、类型和大小上限，但没有真的上传对象存储。真实 S3 直传、下载和解密靠客户端、BI 前端联调手工验证。BI 取上传凭证的接口由 `test_13` 覆盖，还没在 dev 跑；dev 配好 `upload` 段（待办 O-1、O-2）之前，客服取凭证的 3 条会跳过。
- 超时的黑盒：`test_14` 已写（2026-12-09），要在测试环境调短超时后才跑得完（默认 10 分钟），还没跑。
- 两个会员同时分配：`test_15` 已写（2026-12-09），要第二个会员（`IM_TOKEN2` / `IM_USER_ID2`）、至少两位在线没满的客服、待接入为空。2026-12-17 dev 已通过（5.16），那一轮没配 `CS_METRICS_URL`，计数增量没核对。dev 上有人同时进线或结束会话时预期可能不准，失败信息带开始时的客服负载。
- 接待监控指标（S-11，sync-dm-im `46312ca`）：`test_16` 只读核对三个新指标在、待接入数和工作台一致；等待时长、结束次数的增量由 `test_15`、`test_14` 在配了 `CS_METRICS_URL` 时核对。要 dev 部署 `064985a` 并给 assistant-srv 设 `PROMETHEUS_PORT`。
- 压测（任务清单第 5 阶段「压测分配与自动结束」）：`scripts/load_assign.py` 已写，要一批测试会员的 token（`CS_LOAD_MEMBERS_FILE`），还没在 dev 跑。会员数就是同时进线数，一个会员同一时间只有一条接待。
- 非客服账号的用例（`test_12` 的「非客服也能查」、`test_13` 的 40301）共用 conftest 的 `non_agent_client`：gateway 模式用没绑定的账号 ID（`CS_NON_AGENT_ADMIN_ID`，缺省 999999999）直接跑；bi 模式要一个非客服账号的 BI 登录 token（`CS_NON_AGENT_BI_TOKEN`），没配就跳过。
- **客服已读回执（12-08 新增）：2026-12-09 dev 已跑通（5.12）。** james 的 `c4924d7` 新增下行 0x7009，summary 返回 `peerReadSeq`。从 `d257921` 起，客服正开着会话时服务端不再自动推进已读，改由 BI 显式上报；bi-web 在这种情况下会补报已读（`store/modules/csConsole.js` 收到消息时调 `clearUnread`）。
  - 2026-12-09 在 `test_07` 末尾补 `test_agent_read_receipt_0x7009`：客服上报已读后，会员收到 0x7009，summary 的 `peerReadSeq` 前移；再报同一位置不前移，3 秒内不再推。
  - `test_04` 补了 0x7009 帧体和 summary 第 10 个字段的参考字节（本机 protoc 33.2 对 sync-dm-im 的 .proto 编出）。`member_codec.py`、`member_ws.py` 末尾补了对应的字段和命令。
  - 要求 dev 的 assistant-srv 和 im-gateway 含 `c4924d7`，没部署时用例失败并给出提示。跑的时候别在 BI 工作台打开这位会员的会话，bi-web 会自动补报已读，0x7009 可能提前到。
  - 2026-12-17 在 `test_07` 末尾补 `test_agent_read_clamped_to_session`（对应 sync-dm-im `2435f47`，12-16 代码审计 P2-5）：进行中的接待报「会员消息 seq + 10」，返回的已读和 summary 的 `peerReadSeq` 都小于会员下一条；客服结束后会员再发进新接待，对旧接待报超了，已读停在新接待第一条之前。没部署 `2435f47` 时第 1 步失败，这位会员的 `peerReadSeq` 会被推高最多 10 条，会员再发十来条后恢复。2026-12-17 dev 已跑通（5.16）。
- 上行的 `MESChat.msgType` 服务端不读取（im-gateway 只用 `CsChat.contentType`），客户端实际发的值没在 dev 上验证。
- 写操作全部默认关闭，只在 `CS_ALLOW_WRITE=1` 时执行。
- 2026-12-18 补了全链路用例 `test_18`～`test_22`（会员多端、不在线和推送、错误码、工作台推送、会话记录一致性），dev 全量（`e317197`）189 通过、0 失败；14 条新用例里只有推送和 40304 没条件跑，见 5.17。

### 4.5 待产品确认，确认后再定用例预期

- ~~**有进行中会话时点离线。**~~ 已定（2026-12-09）：按需求 v1.9 验收 10 改为被拒（40901），状态保持在线。黑盒用例 `test_07::test_offline_rejected_while_serving`，单元 `acceptance_test.go` 的 `TestAcceptOfflineRules`。
- **自动结束时长。** 原型里可以在后台设置，包括「永不结束」；现在只能改配置文件 `cs.session.timeout`，没有接口。
- ~~**视频。**~~ 已补（2026-12-09）：BI 显示会员发来的视频（封面、时长、大小），点开下载解密后播放，也能保存。2026-12-11 起 BI 也能发视频，用例见 5.14。
- **语音格式。** BI 浏览器录音是 webm/opus，单聊语音是 Speex，和 App 播放能否互通要定。（2026-12-11 已定：BI 用 IM SDK 录成 Ogg Speex，照单聊，见 5.15）

### 4.6 已解决（保留备查）

- bi-api 反代已合入 develop（`bf83eda1`），dev 已部署，`/admin/cs/*` 不再返回 404。`test_02` 的只读用例 2026-12-07 用更新后的 `BI_TOKEN` 跑通。
- 会员 `IM_TOKEN` / `IM_USER_ID`（dev 测试会员）2026-12-07 已更新，`test_05`、`test_07` 已在 dev 跑通（见第 5.6 节）。
- **`MESChat.msgType` 取值。** sync-dm-im 的 `ad3f047`（2026-12-05）已把私人助理的 `msgType` 固定为 1001，已合 develop。cs_test 的 `CS_CHAT_MSG_TYPE` 和 `test_06` 的参考字节已改为 1001（2026-12-07），dev 上 `test_07` 校验下行为 1001 并通过。《客户端开发指南》§6.2、§7 已改为 1001（客户端 2026-12-01 确认），与代码一致。
- 工作台显示会员昵称和金刚号（B-6）：2026-12-08 已合入 bi-web develop（`1faa6e7d`）。dev 重新部署后要核对列表、右侧信息栏和搜索；如果只显示用户 ID，先查客服账号调 `/admin/user/list` 有没有权限。

## 5. dev 环境自测记录（2026-12-05、12-07）

环境：

- bi-api：`https://api-http.baxir4.com`，私人助理路由已部署。
- bi-web：本机 `http://localhost:8080`，`.env.development` 指向上述 dev，`VITE_CS_MOCK=false`。
- 账号：BI `adminId` 107（bryan）。dev 库 `is_super_admin=1`，本轮按约定保持超管，测完未改回。
- 客服：已绑定，昵称「自测客服01」，接待上限 5。测完保持在线（`status=1`）。
- 会员：`.env` 里的 `IM_TOKEN`、`IM_USER_ID` 已过期，会员侧未跑。
- BI 接口是在已登录页面里发的，token 没有写入文件或命令行。断言与 `test_02` 相同。

### 5.1 接口

| 项 | 结果 |
|---|---|
| `GET /me` | code 0。字段含 `agentId`、`status`、`capacity`、`activeCount`、`pendingCount`、`iconUnread`、`isLeader` |
| `GET /sessions/serving` | code 0。`sessions` 为数组，带 `pendingCount` |
| `GET /sessions/pending` | code 0。`sessions` 为数组，带 `pendingCount` |
| `GET /records?page=1&size=10` | code 0。`sessions` 为数组，`total` 为整数。按 `agentId=107` 筛选同样 code 0 |
| `GET /config/agents` | code 0。`agents` 为数组，含已绑定的 107 |
| `POST /me/status` 重复写当前在线 | code 0（对应 `test_02` 的幂等写） |
| `POST /me/status`，`status=9` | code 40001，「状态只能是在线或离线」 |
| 不带 `X-Chat-Admin` 访问 `/me`、`/sessions/serving` | HTTP 403，「权限不足」。请求在 bi-api 登录校验处被拒，没有进到客服错误码 |
| 绑定：五种昵称都空 | code 42203，「简体中文昵称必填」。与开发指南 10.1 和错误码表一致 |
| 绑定：简中昵称 33 字 | code 42203，「昵称不能超过 32 个字」。和代码一致：`assistant-srv/biz/config.go` 的 `checkNicknames` 对超长也返回 42203。要改的是文档：`errcode.go` 的注释、开发指南 10.1 和错误码表、详细设计 9.1 只写了「简中为空或上限小于 1」，应补上「超过 32 字」 |
| `GET /sessions/000000000000000000000000` | code 40001，「会话不存在」 |

### 5.2 工作台 WebSocket（`wss://api-http.baxir4.com/admin/cs/ws`）

| 帧 | 结果 |
|---|---|
| 第一帧 `login` | `login.ack` code 0，`data` 字段与 `GET /me` 相同 |
| `ping` | `pong` code 0 |
| 未知 `type` | `error` code 40001，「不支持的 type」，`reqId` 原样带回 |

### 5.3 bi-web 页面

| 页面 | 结果 |
|---|---|
| `#/csCenter/config` | 列表有 bryan、昵称「自测客服01」、BI 107、在线、进行中/上限 0/5。「最近操作」为空，页面写明操作日志接口还没接入 |
| `#/csCenter/records` | 筛选项齐全，客服下拉含 bryan，当前无会话，显示「暂无数据」 |
| 顶部客服工作台 | 弹窗打开。我的状态为在线，进行中 0，待接入 0，有回复区和加密提示。在线 → 离线 → 在线，服务端 `/me` 的 `status` 依次为 1、0、1，最后保持在线 |
| 入口显隐 | 窗口宽度小于 992px 时（`layout/index.vue` 的 `WIDTH`）导航栏按移动端处理，入口和右侧其他图标一起隐藏（`Navbar.vue`），工作台组件不加载，也不连 WS。放到 1440 宽后出现。测完已取消视口覆盖。属已知限制 |

### 5.4 pytest（不依赖有效登录态）

`test_01_bi_auth.py`、`test_03_member_auth.py`、`test_04_member_codec.py`、`test_06_member_ws_codec.py`：59 条里 58 通过，1 跳过。跳过的是 `test_internal_me_with_wrong_secret_rejected`，只在直连 gateway 时执行。

### 5.5 本轮未覆盖

- （12-05 记录，已于 12-07 补跑，见第 5.6 节）`test_05`、`test_07` 需要有效的会员 `IM_TOKEN` 和 `IM_USER_ID`。跑 `test_07` 时要设 `CS_ALLOW_WRITE=1`，会员会发带 `[cs-selftest]` 前缀的文字，结束时会结束自己开的接待。
- 图片、文件、语音、欢迎语和结束语的修改、解绑（40902、40903）、操作日志、提示音。（欢迎语、结束语已在 12-07 配置，见 5.6）

### 5.6 2026-12-07 会员侧补跑

环境：

- 会员：dev 测试会员，`IM_TOKEN`、`IM_USER_ID` 已更新（`.env`，不入库）。
- 客服：账号 107，已绑定，上限 5，在线。
- BI：`BI_TOKEN` 更新为 bi-web 的登录态，已核对与浏览器 token 一致。
- 写操作：`test_07` 使用 `CS_ALLOW_WRITE=1`。

结果：

| 用例 | 结果 |
|---|---|
| `test_02`（只读） | 全部通过，写用例（`test_status_idempotent_write`）未开 `CS_ALLOW_WRITE`，跳过 |
| `test_05` | 6 条通过；`test_mute_idempotent_write` 未开写，跳过 |
| `test_07` | 2 条全部通过 |

`test_07` 覆盖的内容：

- 会员发文字，同一 `clientMsgId` 重发返回原 seq（去重）。
- 客服时间线解出的明文与会员发的一致（密文链路）。
- 客服回复下行 0x7004：发送方为私人助理 uid，`encrypt=1`，下发后会员有未读。
- 会员已读上报，客服已读上报。
- 客服结束：会员收到结束语（sysCode=2），会话有 `endedAt`。
- 结束后会员再发消息，进入新接待（验收 13）。
- 版本门控：同一会员的 H5 收到客服回复和已读回执；App 在门槛两侧各取一个版本（超签 2.31.9 / 2.32.0，上架 1.5.5 / 1.5.6），达到的收到、没达到的收不到。

问题与处理：

1. **dev 结束语缺失（配置问题）。** 首次 `test_07` 在第 6 步失败：会员没收到结束语。原因是 dev 的 `sys_prompt` 只配了「消息已保存」（kind 3、4），欢迎语（kind 1）和结束语（kind 2）为空。`assistant-srv/biz/end.go` 的 `endPrompt` 在没有文案时不写结束语，所以会员收不到。已在 dev 的 BI 配置里补上简中欢迎语和结束语，文案带 `[自测]` 前缀，原有 4 条「消息已保存」文案保留。开发指南 10.3 的「简中必填」是保存时的校验；欢迎语和结束语没有默认文案，从没配过就不写，所以首次运行时欢迎语也没有写。每个环境上线前都要先配好，已记入第 4 节。
2. **`test_05` 的 `msg_by_seq` 断言改为升序。** 原断言要求降序，但契约 R1 的响应字段写明 `msgs` 为 seq 升序，服务端返回正确，修正的是测试用例。
3. **测试框架两处修复（`cs_test/client.py`）。**
   - `CsMemberClient.call()` 对 200 且空响应体的接口也解码。`/cs/v1/summary` 在会员没有会话、dev 也没配私人助理名称和图标时返回空体，这是合法的 protobuf（字段全为默认值），之前被误判为失败。配了名称和图标后，没有会话也会带 `names`、`iconUrl`、`profileVer`（`assistant-srv/biz/history.go` 的 `Summary`）。
   - `CsBiClient` 的 `session(sid)` 方法被 `BaseClient.session`（`requests.Session`）遮住，改名为 `session_detail(sid)`，`test_07` 同步修改。

本轮未覆盖：

- 图片、文件、语音的会员端往返（`test_07` 已覆盖，见 5.8）。
- 超时自动结束（需要把 `cs.session.timeout` 调短）。
- 两个会员同时进待接入、分配给不同客服（需要多个会员账号）。
- BI 写用例：`test_02` 的状态幂等写、`test_05` 的 mute 幂等写（需要 `CS_ALLOW_WRITE=1` 单独跑）。

### 5.7 2026-12-07 任务 B-1：「客服中心」菜单与「客服」角色（dev）

配置：

- 一级菜单「客服中心」（408）、「会话记录」（409）、「客服配置」（410）；角色「客服」（314）只含 408、409。`admin`、`开发1` 角色已追加三个菜单。stg、生产执行 bi-api 仓库的 `docs/sql/2026-12-07-cs-center-menu.sql`，不写死 ID。
- bi-web：去掉 dev 用的隐藏路由 `/csCenter`，页面全部走后台下发的菜单；顶栏图标改为服务端决定（`/me` 返回 40301 就隐藏），不再看 BI 角色，因为 BI 登录接口不返回角色标识，`user.roles`、`user.permissions` 一直是空数组。

验证（账号 107，重新登录后）：

| 项 | 结果 |
|---|---|
| 侧边栏 | `navigation_menu` 下发 34 个一级菜单，最后一个是「客服中心」，点开有「会话记录」「客服配置」 |
| `会话记录` | 面包屑「首页 / 客服中心 / 会话记录」，列表是真实会话 |
| `客服配置` | 欢迎语、结束语、客服 107、最近操作占位都正常 |
| 直接刷新 `#/csCenter/records` | 能打开（动态路由生效） |
| 前端单元（`CS_RUN_UNIT=1`，test_10 的 node 部分） | 6 项通过 |

发现并修复：会话记录页进页时弹「数据正在处理，请勿重复提交」。原因是 `csAdmin.biAdmins` 用 POST 查询，列表和客服下拉同时调用，被防重复提交拦截器拦下，同时「接待客服」退回显示昵称。已给 `biAdmins` 加 `repeatSubmit: false`，提示消失，接待客服显示后台名称。

未验证：「客服」角色的账号实际登录后的菜单（dev 没有只挂该角色的账号），上线 SQL 没有在 MySQL 上实际执行。

### 5.8 2026-12-07 附件（图片、文件、语音）往返（dev）

环境：同 5.6（dev 测试会员、客服 107，`CS_ALLOW_WRITE=1`）。消息体里的地址是 `https://cs-selftest.invalid/...`，没有上传对象存储。

结果：`test_07` 新增 6 个用例全部通过（`test_attachment_round_trip` × 图片、文件、语音；`test_member_oversized_attachment_rejected` × 图片、文件、语音），原有 2 个用例和 `test_05` 一并复跑通过（15 项，约 46 秒）。离线 `test_08` 33 项通过。`CS_RUN_UNIT` 全量 118 通过，仍是 im-gateway 两个包在 Windows 上编译失败（`gev`）。

验证的内容：

- 会员发图片、文件、语音：ACK 带 seq；同一个 `clientMsgId` 重发返回原 seq。
- 客服时间线：`msgType` 是 2、3、4；解出的 `BMessage` 里 `url`、`thumbUrl`、`thumbData`（图片用 32KB，客户端上限）、`teaKey`、`MD5`、`fileLength`、`fielName`、`duration`、宽高、`extension`、`logicType=1` 原样一致，文件的 `contentType` 是 6。
- 客服回复同类型附件：返回的消息 `msgType` 对；会员收到 0x7004，`contentType` 对，发送方是私人助理，正文是密文，不含明文地址和 `teaKey`；回 0x7003、已读后 `readSeq` 前移；客服时间线里解出回复的原样 `BMessage`。
- 会员 `by_seq` 历史：两条附件的 `msgType`、`senderType` 对，只有密文。
- 超限：图片正文（内嵌缩略图 160KB）→ 41302；文件、语音正文（20KB 以上的多余字段 160KB）→ 40001。会员侧返回的 ACK `errcode` 同上、`seq` 为 0；客服侧回复被拒后不落库。

没有覆盖：

- 真实 S3 直传、取 STS 凭证、下载后按 `teaKey` 解密（服务端不参与，要客户端或 BI 前端联调）。
- 会员收到的下行密文的内容解密（没有会员侧私钥，只能验证是密文、类型对、不含明文地址）。
- 下行发送给不同客户端平台（H5、App）的密文差异。
- 语音格式（拟改 MP3，待各端确认）：测试里 `extension` 取 `mp3` 只是占位，服务端不校验。
- ~~`fileEncryptType` 的数值~~：2026-12-11 照 H5 SDK 定为 1 不加密、2 只加密文件头、3 整体加密；测试文件取 2、视频取 3，服务端原样透传。

### 5.9 2026-12-08 坏密文 40001 与 dev 全量回归

背景：会员上行零补齐（非 PKCS#7）时，之前 assistant-srv 统一返回 50301（可重试），客户端反复重试。`9c2d5463`（已合 develop `55a65f0e`）改为 crypto-srv 返回码 2、assistant-srv 返回 40001。

新增用例：

- `test_07_member_flow.py::test_member_zero_padded_cipher_rejected_as_40001`：会员发零补齐密文，断言 `CS_CHAT_ACK` errcode 为 40001（不是 50301）、`seq == 0`。`member_ws.send_bmessage` 增加 `s_content` 参数用于负向测试。

结果（dev，`CS_ALLOW_WRITE=1`，`pytest cs_test/tests/test_02_bi_workbench.py test_05_member_live.py test_07_member_flow.py`）：22 项全部通过，约 48 秒。

- `test_02`：6 项，含 `test_status_idempotent_write`。
- `test_05`：7 项，含 `test_mute_idempotent_write`。
- `test_07`：9 项，含文字、图片、文件、语音往返，超限拒绝 × 3，版本门控，零补齐 40001。

同日 dev 日志（最近 24 小时）：有 14 次 `rejected bad cipher`，全部是 crypto-srv `member padding: bad pad length`，同一个会员账号，客户端仍在零补齐上行，属于客户端侧问题。

### 5.10 2026-12-08 F4：BI 工作台 WS 断线重连后按 seq 补齐（dev）

新增文件：

- `cs_test/bi_ws.py`：工作台 WS 客户端（JSON 帧，`login` → `login.ack`，见 `sync-bi-web/.../connection/protocol.js`）。
- `cs_test/tests/test_09_bi_reconnect.py::test_reconnect_gap_fill`。

用例步骤：

1. 会员发一条，确认接待在本客服名下。
2. 工作台 WS 登录成功后断开，记下本地位置（断开前时间线最新页的最大 seq）。
3. 断线期间，会员连发两条（b1、b2）。
4. 工作台 WS 重连登录，收 3 秒推送，只记录、不断言。
5. 按前端「往更新补齐」复刻：从最新页往前翻 `timeline`（`beforeSeq`、`limit=20`），直到 `fresh.length < page.length` 或翻过本地位置。断言 b1、b2 都在，seq 与发送时一致，明文一致，seq 不重复。
6. 会员用 b1 的 `clientMsgId` 重发：返回原 seq，补齐结果不增加。

结果：1 项通过（约 8 秒）。重连后收到的 `message.new` 为 0 条，和 `agent_ws.go` 的"不重放"一致。所以断线期间的消息只能靠 HTTP 补齐，前端 `resumed` 后的补齐逻辑是必需的。

未覆盖：

- 断线期间有多个会话、多个会员时的补齐（需要多个会员账号）。
- 断线期间有附件消息的补齐（附件的明文 BMessage 在补齐结果里原样返回，逻辑同文字，未单独验证）。
- 真实网络中断（网关侧 75 秒无心跳断开）：用例是主动关闭 WS 模拟断线，没有等服务端超时。

### 5.11 2026-12-08 F6：客服配置写操作（dev）

新增文件：

- `cs_test/tests/test_11_config_writes.py`（8 项）。
- `cs_test/client.py` 的 `CsBiClient` 增加 `put`、`delete`（`_request`）。

结果：7 项通过，2 项跳过（共 9 项）。新增 `test_unbind_blocked_while_serving_40902`：会员发一条让客服 107 有进行中会话，DELETE 返回 40902，绑定状态不变，最后结束接待。

通过的用例（全部拒绝、不改数据，或写后还原）：

- 昵称和上限校验：简中为空（42203）、缺简中（42203）、简中超 32 字（42203）、不支持的语言（40001）、上限为 0（42203）。拒绝后昵称和上限不变。
- 昵称编辑：加一个英文昵称，列表和响应里都能查到，然后还原，还原后和修改前一致。
- 不存在的客服：编辑、解绑都返回 40001。
- 欢迎语、结束语：文案类型错误、不支持的语言、超 200 字、简中为空、空列表，都返回 40001，拒绝后不变；原样回写后不变。
- 会员侧名称和图标：简中为空、超 32 字、不支持的语言、图标不是 http(s)，都返回 40001，拒绝后不变。

跳过的用例：

- `test_unbind_guard_without_unbinding`：测试客服既不是组长，也没有进行中会话。DELETE 会真的解绑，这里不做。40903（组长不能解绑）需要先把组长设为测试客服，会改 dev 的组配置，待确认后再做。
- `test_client_profile_roundtrip_idempotent`：dev 上会员侧名称 `names={}`，没配简中，原样回写会被校验拒绝。配好后这条用例会自动执行。

未覆盖：

- 真正的绑定、解绑成功：需要专门的测试客服账号。2026-12-08 尝试用 `cs_test/scripts/create_bi_test_admin.py` 在 dev 的 BI 后台建无角色的管理员，两次都被服务端以 50023「手机号和谷歌验证器至少绑定一个」拒绝（用过的手机号 15527133333），没有写库。决定：这两条用例保持跳过，F6 以现在的覆盖收尾。以后有可用的测试客服账号（给出 ID）再补。
- 40903（组长不能解绑）：dev 默认组没有组长，`test_leader_blocks_unbind_40903_then_restore` 会跳过。要跑需要 dev 设一个组长且保留（API 无法把组长恢复成 0），同样不做。
- 组长更换、默认组改名：会改变 dev 的组配置，这里未做。
- 「最近操作」：没有查询接口。

### 5.12 2026-12-09 dev 全量回归（含 test_14～16）

用户在另一台机器上跑（工作区根 `.env` 由 pytest 自动加载，BI 登录和主会员 token 有效）：**152 通过、13 跳过、1 失败**，耗时 81 秒。
从通过的用例看，dev 已部署 B-11、昵称 20 字（`3e704cd`）和 0x7009（`c4924d7`）；监控指标（`46312ca`）和 0x7009 门控（`adaf208`）是否已部署这一轮看不出来。报告只列了失败和跳过，下面的「通过」是按排除法得出的。

**通过（这一轮新验收的）**

- `test_12` 用户详情「客服会话」条数：和会话记录按同一 userId 的 total 一致、不存在的用户 0、非法参数 40001、未登录被拒（B-11，验收 18）
- `test_11` 昵称 20 字边界：20 字能存，21 字（简中、英文）被拒 42203，结束时还原（验收 22）
- `test_07` 客服已读回执：客服上报已读后会员收到 0x7009，summary 的 `peerReadSeq` 前移，重复上报不再推
- `test_13` kind 不合法 40001、未登录被拒
- 其余既有用例（`test_02`～`test_09`、`test_11`）照常通过

**失败 1 条**

- `test_15_two_members_assign`：第二个会员（`IM_USER_ID2` / `IM_TOKEN2`）取 `/cs/v1/key` 返回 HTTP 401，登录态失效，不是分配的问题。主会员正常。`multi_member.member_from` 遇到 401 时的报错已改成直接提示更新哪个变量。

**跳过 13 条**

| 原因 | 条数 | 要补什么 |
|---|---|---|
| 没配非客服账号的 BI token（`test_12` 的「非客服也能查」、`test_13` 的 40301） | 2 | 一个没有客服角色的 BI 账号的登录 token，填 `CS_NON_AGENT_BI_TOKEN` |
| 附件上传凭证返回 50301（`test_13` 的图片、语音、文件） | 3 | 运维配 assistant-gateway 的 `upload` 段和 Cognito 密钥（O-1、O-2） |
| 没配 `CS_METRICS_URL`（`test_16`） | 4 | assistant-srv 设 `PROMETHEUS_PORT` 后，给出各实例的 `/metrics` 地址 |
| 超时用例默认不跑（`test_14`） | 1 | 测试环境调短超时后设 `CS_RUN_TIMEOUT=1`、`CS_SESSION_TIMEOUT_SEC` |
| dev 上本来就不跑：`test_01` 的 gateway 内部密钥校验（走 bi 反代）、`test_11` 的 40903（没有组长）、`test_11` 的真解绑（会解绑测试客服） | 3 | 不处理 |

**还没跑的**：`test_15`（换第二个会员的 token 后重跑）、`test_14`、压测脚本 `scripts/load_assign.py`。（`test_16` 已补跑，见下）

**补跑 `test_16`（2026-12-09）**

运维给 dev 的 assistant-srv 设了 `PROMETHEUS_PORT=9090`，dev 只有一个副本，已经被 Prometheus 抓取（`job="dev/im-assistant-srv"`）。
Pod 地址是集群内网地址，测试机访问不到，所以 `CS_METRICS_URL` 改填 Prometheus 的地址。结果 3 通过、1 失败：

- 通过：三个新指标都在（当时待接入 0、等待时长样本 1、`assistant_session_end_total{reason="timeout",from="serving"}` 为 1）；待接入数和工作台的待接入列表一致。可以确认 dev 已部署 `46312ca`。
- 失败：`test_session_end_counter_labels` 要求只有 `reason`、`from` 两个标签，经过 Prometheus 读时多了 `job`、`namespace`、`pod`、`instance` 等抓取标签。指标本身没问题，`reason`、`from` 的取值是对的。

已修用例：

- 核对标签时先去掉 Prometheus 的抓取标签（`metrics_scrape.SCRAPE_LABELS`），剩下的业务标签必须正好是 `reason`、`from`，仍能发现带用户、会话 ID 的标签。
- `CS_METRICS_URL` 也可以填 Prometheus 的 `/federate` 或 `/api/v1/query` 地址。
- 经过 Prometheus 时数据晚一个抓取周期，`test_14`、`test_15` 和压测脚本核对计数增量时最多等 `CS_METRICS_LAG_SEC`（默认 90 秒）。不改的话，这两个用例经过 Prometheus 跑时会误报「计数没有增加」。
- 在本地假后端上验证过：直读 `/metrics`、`/federate`、查询 API 三种地址下 `test_14`、`test_15`、`test_16` 都通过，压测脚本经过 `/federate` 也正常；改之前的代码经过 `/federate` 能复现这条标签失败。

待重跑：用同一个 Prometheus 地址再跑一次 `test_16`。

**补用例（2026-12-09）：有进行中时点离线被拒**

assistant-srv 按需求 v1.9 验收 10 改了：名下还有进行中会话时点离线返回 40901「还有进行中会话，结束后才能离线」，状态保持在线，会话不转移（之前是进入申请离线）。
新增 `test_07::test_offline_rejected_while_serving`（需 `CS_ALLOW_WRITE=1`，客服在线且未满）：会员发一条进到本客服名下 → 客服点离线 → 断言 40901、`me.status` 仍为 1、会话没结束且仍在进行中列表。
服务端还是旧版本时会进申请离线，用例失败并在收尾时点回在线，不让测试客服停在申请离线。

待跑：dev 部署 assistant-srv 新版本后跑 `test_07`。

### 5.13 2026-12-10 补用例：客服配置「最近操作」（B-10）

接口是 2026-12-09 补的（sync-dm-im `0c91258`，develop `d1b5d84`）：`GET /cs/admin/v1/config/oplogs?limit=N`，按时间倒序，
不传或 0 取 50 条、最多 200 条，只给超级管理员。新增 `tests/test_17_config_oplogs.py`：

| 用例 | 断言 | 需要 |
|---|---|---|
| `test_oplogs_default_list` | 最多 50 条；每条 id（24 位十六进制）、opType 1～13、operatorType 1～3（系统操作 operatorId 为 0）、targetType 1～5、createTime 毫秒；分配和结束的 detail 带 sessionId；detail 里没有 body、content、text 等正文字段；按 createTime 倒序，id 不重复 | 只读；没有日志时跳过 |
| `test_oplogs_limit` ×3 | limit=1 最多 1 条，limit=0 按 50，limit=500 最多 200 | 只读 |
| `test_oplogs_bad_limit_rejected` ×3 | limit 为 -1、abc、99999999999 返回 40001 | 只读 |
| `test_oplogs_without_auth_rejected` | 不带鉴权被拒 | 只读 |
| `test_oplogs_requires_super_admin` | 非超级管理员 40305 | bi 模式要 `CS_NON_AGENT_BI_TOKEN` |
| `test_nickname_edit_shows_in_oplogs` | 改英文昵称再还原后，最近 50 条里有两条 opType 8：管理员操作（bi 模式下操作人就是 `BI_TOKEN` 的账号）、targetType 2、targetId 为当前客服；还原那条排在前面；from、to 和改前改后一致 | `CS_ALLOW_WRITE=1` |

本地验证（2026-12-10）：用假 assistant-gateway（gateway 模式）跑，10 条全部通过。再把假后端分别改成正序返回、不校验超级管理员、
detail 带正文、改昵称不写日志、改昵称记成客服本人操作，用例都会失败。上限 200 只能核对「不超过」，记录不到 200 条时看不出截断。

待跑：dev 部署含 `0c91258` 的 develop 后跑（只读 + `CS_ALLOW_WRITE=1`）。

### 5.14 2026-12-11 补用例：视频（BI 也能发）

需求变更：私人客服支持视频消息，会员发、BI 发都要。格式照单聊视频（查 H5 SDK `k2-im` 0.3.1，与 iOS 示例一致）：
`CsMsgType` 5，明文 `contentType` 3，地址写 `content`（BI 另写一份 `url`），封面 JPEG 内嵌 `thumbData`（单聊 ≤24KB），
整体 TEA 加密、`fileEncryptType` 3，时长单位秒；传单聊视频桶，上限 200MB、5 分钟。

`member_crypto.ATTACH_KINDS` 加了 `video`，下面这些参数化用例自动多出视频一项：

| 用例 | 视频的断言 | 需要 |
|---|---|---|
| `test_08` 参考向量 | Python 编出的视频 BMessage 和 bi-web `bmessage.js` 逐字节一致 | 离线 |
| `test_08::test_content_type_mapping` | 视频 `CsMsgType` 5 → 明文 3 | 离线 |
| `test_08` 加密规则、样例字段、上行帧 | 视频整体 TEA；`content` 等于 `url`；`fileEncryptType` 3 | 离线 |
| `test_07::test_attachment_round_trip[video]` | 会员发带 24KB 封面的视频能发（旧版按文件的 16KB 兜底会被拒）；客服回复视频；下行、历史都只有密文 | dev 部署含视频改动的 assistant-srv、assistant-gateway |
| `test_07::test_member_oversized_attachment_rejected[video]` | 正文超过图片同档上限（默认 80KB）返回 40001 | 同上 |
| `test_13::test_agent_gets_credentials[video]` | `kind=video` 能取到凭证（视频桶） | 运维配 `upload.buckets.video`，没配时 50301 跳过 |
| `test_13::test_bad_kind_rejected` | `video` 不再是非法 kind，改用 `album`、`VIDEO` 测 40001 | — |

本地（2026-12-11）：离线部分全部通过（cs_test 110 passed，其余要环境的跳过）。待跑：dev 部署后跑 `test_07`、`test_13`。

**2026-12-11 同日补：BI 附件格式按单聊（H5 SDK）对齐。** 用户确认按 SDK 改：文件明文 `contentType` 6 → 11，
文件 `fileEncryptType` 1 → 2（1 在单聊是「不加密」），内嵌缩略图 `thumbData` 改明文，附件地址 `content`、`url` 都写。
`member_codec.BM_CONTENT_TYPE`、`FILE_ENCRYPT_SIMPLE`、`member_crypto.attachment_bmessage` 跟着改；`test_08` 的参考向量用 bi-web
重新编出（加了 `content`，文件改 11、2），断言同步。服务端不看这些值，`test_07` 往返只核对原样透传。

### 5.15 2026-12-11 补用例：BI 发语音（照单聊）

需求：BI 客服回复语音，会员 App、H5 能放；BI 能放会员发来的 Speex。格式照单聊（james 方案 Q34，H5 SDK `k2-im` 0.3.1）：
16 kHz 单声道 Ogg Speex，`extension` 写 `ogg`，`duration` 写**毫秒**，整体 TEA 加密、`fileEncryptType` 3，地址 `content`、`url` 都写。
bi-web 用 IM SDK 录音、编码、解码（`feature/personal_assistant_new`）。

| 用例 | 语音的断言 | 需要 |
|---|---|---|
| `test_08` 参考向量 | 语音 BMessage（7000 毫秒、ogg、`fileEncryptType` 3）和 bi-web `bmessage.js` 逐字节一致 | 离线 |
| `test_08::test_sample_attachment_fields[voice]` | 自测样例语音时长毫秒、扩展名 ogg、`fileEncryptType` 3 | 离线 |
| `test_07::test_attachment_round_trip[voice]` | 样例改成毫秒和 ogg 后往返仍原样透传（服务端不看这些值） | dev |

本地（2026-12-11）：离线部分全部通过（cs_test 110 passed，其余要环境的跳过）。

待验收（dev 部署 develop 后，手工）：BI 录一条语音发给 H5 会员、App 会员，实际听、时长显示对；会员各发一条给 BI，BI 能放。
iOS 单聊发、收语音的时长单位要 iOS 同事确认（附件联调待办 C-8）。

### 5.16 2026-12-17 dev 全量回归（12-16 代码审计修复上 dev 后）

dev 环境的 Cursor 按 `DEV_RUN_20261217.md` 跑：**178 通过、41 跳过、0 失败**，耗时 111 秒。这一轮 dev 上的版本：

- sync-dm-im develop `fb6354b`：assistant-srv、assistant-gateway，镜像 tag `fb6354b8fbaa-dev`，两个新 pod 都打印了 `add logs 20261217`。包含 12-16 审计修复 `91df71c`、`2435f47`、`c5d7557`、`dc03a49`。
- sync-dm-api develop `329a579f4`：user-srv（api-user）。

**跑通之前处理的三个环境问题**

1. **会员、BI 发消息全部返回 50301。** api-encrypt 日志是 `rpc: can't find method GetAssistantTeaKeyRaw`。
   - 原因：sync-dm-api develop 当天的一次合并（`7976ad6ce`）在解决 `api-common/proto/user/pbApiCommonUsers.proto` 的冲突时丢了 `rpc GetAssistantTeaKeyRaw`。重新生成代码后，user-srv 不再注册这个方法。
   - 处理：`329a579f4` 补回这个 rpc，重发 user-srv。
2. **补回后仍是 50301。**
   - 原因：dev api-user 的配置里没有 `assistant.key_uid`，启动日志是 `assistant keys init skipped`，`GetAssistantTeaKeyRaw` 返回 403。
   - 处理：运维加上 `assistant: key_uid: 10000`，重启后日志是 `assistant keys init finished, uid=10000`。
   - 会员拉历史（`msg_by_seq`）时整页一起转加密，转失败整页返回 50301。`test_05` 的两条 `msg_by_seq` 失败也是这个原因，配好后通过。
3. **`test_agent_read_clamped_to_session` 失败。** 上报 100000462，服务端原样返回。
   - 原因：dev 的 assistant-srv 还是旧镜像 `58bb0aaf6942-dev`。dev 的 Jenkins 只重编有代码改动的服务。
   - 处理：在 develop 给两个服务的启动日志加版本标记（`fb6354b`），重发这两个服务。
   - 这次失败把会员 A 的 `peerReadSeq` 推到了 100000462。会员 A 又发了 6 条（seq 到 100000469）后重跑，前置检查才通过。

**这一轮新验收的**

- `test_07::test_agent_read_clamped_to_session`（`2435f47`，审计 P2-5）通过：进行中和已结束的接待，上报超出范围时都被夹住，`peerReadSeq` 不会越过会员的下一条消息。
- `test_15_two_members_assign` 通过，这是 dev 上第一次记录通过。没配 `CS_METRICS_URL`，等待时长的计数增量没核对。
- `test_05` 的两条 `msg_by_seq` 在 key_uid 配好后恢复。`test_07::test_agent_read_receipt_0x7009` 照常通过。
- WS 每 5 分钟复核登录（`c5d7557`）和推送发 Kafka 失败的处理（`91df71c`）没有自动化用例，靠手工验证：工作台开着时解绑客服；在 Prometheus 看 `assistant_push_total{result="failed"}`。

**各文件结果**

| 用例文件 | 通过 | 跳过 |
|---|---|---|
| `test_01_bi_auth` | 4 | 1 |
| `test_02_bi_workbench` | 6 | 0 |
| `test_03_member_auth` | 4 | 0 |
| `test_04_member_codec` | 21 | 0 |
| `test_05_member_live` | 7 | 0 |
| `test_06_member_ws_codec` | 46 | 0 |
| `test_07_member_flow` | 16 | 0 |
| `test_08_member_attachment_codec` | 43 | 0 |
| `test_09_bi_reconnect` | 1 | 0 |
| `test_10_unit_repos` | 0 | 26 |
| `test_11_config_writes` | 9 | 2 |
| `test_12_user_session_count` | 6 | 1 |
| `test_13_bi_upload_credentials` | 5 | 5 |
| `test_14_timeout_auto_end` | 0 | 1 |
| `test_15_two_members_assign` | 1 | 0 |
| `test_16_metrics` | 0 | 4 |
| `test_17_config_oplogs` | 9 | 1 |

**跳过 41 条**

| 原因 | 条数 | 要补什么 |
|---|---|---|
| 单元自测默认不跑（`test_10`） | 26 | 设 `CS_RUN_UNIT=1`，测试机要有 Go 工具链和各仓库 |
| 附件上传凭证返回 50301（`test_13` 的图片、语音、文件、视频） | 4 | 运维配 assistant-gateway 的 `upload` 段（O-1、O-2），和 12-09 的状态一样 |
| 没配 `CS_METRICS_URL`（`test_16`） | 4 | 照 5.12 填 dev Prometheus 的地址 |
| 没配非客服账号的 BI token（`test_12`、`test_13`、`test_17` 各 1 条） | 3 | 一个没有客服角色的 BI 账号的登录 token，填 `CS_NON_AGENT_BI_TOKEN` |
| 超时用例默认不跑（`test_14`） | 1 | dev 调短超时后设 `CS_RUN_TIMEOUT=1` |
| dev 上本来就不跑：`test_01` 的 gateway 内部密钥校验（走 bi 反代）；`test_11` 的 40903（没有组长）和真解绑 | 3 | 不处理 |

### 5.17 2026-12-18 补用例：全链路（test_18～test_22）

不再按会员端、BI 端分工，把整条链路上还没有黑盒用例的地方补齐。都是 dev 黑盒、会写数据（`CS_ALLOW_WRITE=1`），会员和客服的前提同 `test_07`。给 Cursor 的跑法见 `DEV_RUN_20261218.md`。

| 文件 | 用例 | 断言 | 额外需要 |
|---|---|---|---|
| `test_18_member_multi_device` | `test_own_message_synced_to_other_device` | App 发的消息 H5 收到 0x7004：同 seq，sMsgId 是 clientMsgId，发送方是会员本人，密文；App 自己不再收到 | 这个 token 能同时登 App 和 H5 |
| | `test_read_syncs_unread_to_other_device` | App 上报已读：0x7006 未读 0；H5 收到 0x7008（和 0x7006 一致），App 不收；summary 同步；报更小不回退；报超了按最大 seq | 同上 |
| `test_19_member_offline_push` | `test_offline_member_pulls_reply` | 两端都不在线时客服回复：summary 未读加 1、lastMsg 是这条；msg_by_seq 往新拉到它（msgId 和客服时间线里那条一致、发送方、类型、密文非空；客服回复不带 clientMsgId）；上线已读后未读 0 | — |
| | `test_push_result_by_mute_and_focus` | `assistant_push_total`：免打扰 `muted`、App 停在会话页 `on_page`、其余按令牌（`sent`、`no_token` 等）各至少加 1；结束时还原免打扰 | `CS_METRICS_URL` |
| `test_20_reply_errors` | `test_reply_retry_idempotent_and_ended_40303` | 同一 clientMsgId 重发返回原 seq、只存一条、不再下发；结束后新回复 40303、重复结束 40303，原 clientMsgId 重发仍返回原来那条 | — |
| | `test_reply_text_too_long_41301` | 客服回复超长文字 41301、不落库，之后照常可回复 | — |
| | `test_member_text_too_long_41301` | 会员发超长文字：CS_CHAT_ACK 41301、没有 seq | — |
| | `test_member_send_rate_limited_42901` | 一个窗口内连发 25 条：有 42901 且没有 seq，成功的不超过 20 条；过一个窗口又能发 | — |
| | `test_reply_and_end_other_agents_session_40302` | 回复、已读、结束别的客服的进行中会话：40302 | dev 上要正好有，没有就跳过 |
| | `test_reply_and_end_pending_session_40304` | 回复、结束待接入会话：40304 | dev 上要正好有，没有就跳过 |
| `test_21_bi_ws_events` | `test_message_new_and_focus` | message.new 带明文、未读、notify=true；focus 这条会话后 notify=false，未读不减 | bi 模式（`BI_TOKEN`） |
| | `test_session_assigned_and_ended_events` | 新接待推 session.assigned（userId、agentId 对）；客服结束推 session.ended，endReason 1 | 同上 |
| | `test_status_changed_events` | 切离线、切回在线各一条 status.changed；重复切离线不推 | 同上；开始时没有进行中的会话 |
| `test_22_records_consistency` | `test_ended_session_records_match_conversation` | 会话记录（状态、接待人、结束方式、消息数 3）、会话详情字段、记录里的消息（升序、明文一致）、客服对话区、会员 msg_by_seq（会员可见的 msgId 一致）五处一致 | — |

公共函数追加在 `flow_helpers.py`（`connect_as`、`summary_of`、`end_serving_of`、`reply_text`、`bi_ws_url` 等）、`bi_ws.py`（带缓冲的 `CsBiWsBuffered`，支持 focus 和按字段等事件）、`client.py`（`record_messages`）末尾。

写的时候按 sync-dm-im develop 核对过服务端行为，有几处和直觉不一样，用例按服务端写：

- 「2000 字」只是 bi-web 输入框的限制；服务端按密文字节限长（`cs.limit.text_cipher_bytes`，样例配置 16384），客服回复和会员发送超了都是 41301。
- 42901 是会员发送限流（`send_window` 内最多 `send_per_window` 条，默认 10 秒 20 条，固定窗口），客服回复不限流。
- 客服回复先按 clientMsgId 判重，再看会话状态，所以结束后用原 clientMsgId 重发返回原来那条，不是 40303。
- 厂商推送不看会员在不在线，只看免打扰和 App 是否停在会话页（0x7007）；H5 不推送。
- 新接待的分配走 drain（异步），第一条会员消息分发时可能还没分配，那时客服收不到 message.new，只收 session.assigned。`test_21` 先发一条开场消息，再看后面那条。
- 会员收到的消息是按自己端公钥转加密的，测试端没有会员私钥，会员侧只核对消息身份；正文一致由客服侧（时间线、会话记录、message.new）核对。
- 会员拉到的消息只有会员自己发的才带 clientMsgId，客服回复的是空串（`send.go` 的 `csMsgOf`，单元测试 `read_history_test.go` 也这么断言），会员侧按 msgId 认客服回复。

本地（2026-12-18）：14 条都能收集，没配 dev 时全部按前提跳过。还没在 dev 跑。

**2026-12-18 dev 首跑**（Cursor，`3d85723`）：10 通过、1 失败、3 跳过，耗时 87 秒。

- 失败：`test_19::test_offline_member_pulls_reply` 断言客服回复的 `clientMsgId` 等于 BI 发的，会员侧实际是空串。这是用例写错了，服务端按设计不给会员客服回复的 clientMsgId。已改成按客服时间线里那条的 msgId 认，并断言 clientMsgId 为空。待重跑。
- 跳过：`test_19` 推送用例（没配 `CS_METRICS_URL`）；`test_20` 的 40302、40304（dev 上没有别的客服的进行中会话，也没有待接入会话）。
- 通过的 10 条：`test_18` 两条、`test_20` 四条（判重和 40303、客服和会员 41301、会员 42901）、`test_21` 三条、`test_22` 一条。

**2026-12-18 dev 重跑与全量**（Cursor，`76e2fce`）：

- `test_19::test_offline_member_pulls_reply` 重跑通过。至此 14 条里 12 条在 dev 上通过过：推送用例没配 `CS_METRICS_URL`，40304 在 dev 上没有待接入会话，这两条一直没跑。
- 全量 183 通过、0 失败、50 跳过，耗时 204 秒。旧用例 `test_01`～`test_17` 178 通过、41 跳过，和 12-17 一致。
- 新用例在全量里 5 通过、9 跳过。其中 7 条要求会员 A 的接待在 107 名下，都在 `find_session` 跳过。原因是全量按文件名顺序跑，`test_15` 在新用例前面：它让会员 A、B 同时进线，按负载分给两位在线客服，bi 模式只能结束分给 107 的那条；这次会员 A 那条分给了另一位客服，挂到超时，后面的新用例全落进这条接待。40302 用例也因此借这条接待跑通了。
- 处理：`cs_test/conftest.py` 末尾加了 collection 钩子，把 `test_15` 挪到最后跑。

**2026-12-18 按新顺序再跑全量**（Cursor，`e317197`）：189 通过、0 失败、44 跳过，耗时 196 秒。

- `test_15` 排在 `test_18`～`test_22` 之后，照常通过。
- 新用例 11 通过、3 跳过：推送用例（没配 `CS_METRICS_URL`）、40302（dev 上没有别的客服的进行中会话；上一轮全量里通过过）、40304（dev 上没有待接入会话）。
- 其余 41 条跳过和 12-17 相同：单元测试没开、没配指标地址、附件凭证 50301、没配非客服 token、默认组没有组长、超时用例没开、bi 模式不直连 gateway。
- 14 条新用例里只有推送和 40304 在 dev 上没跑过。

**补用例（2026-12-23）：客服挂起**

需求 v1.17（2026-11-23）的客服状态是在线、挂起、离线三种，之前按 v1.9 只做了两种，QA 在 stg 提了 #10435。这次补上：`status=3`，不再分配新会话，已接入的照常回复和结束，全部结束后仍是挂起。

| 文件 | 用例 | 验证 | 前提 |
|---|---|---|---|
| `test_23_bi_suspend` | `test_suspend_keeps_serving` | 有进行中时能挂起；离线仍被拒（40901）；能回复、能结束；结束后仍是挂起（验收 37） | 客服在线且没满 |
| | `test_suspended_agent_gets_no_new_session` | 挂起后会员进线不分给他；改回在线后待接入补进来（验收 37、38） | 同上；有另一位在线没满的客服时，补分配那段跳过 |
| | `test_suspend_when_idle_can_go_offline` | 没有进行中时，挂起和离线可以互相切 | 开始时没有进行中的会话 |

- assistant-srv 没部署挂起时，切挂起返回 40001，三条都失败，提示里写了原因。
- 会员看到的「不在线」和「接待已满」两句、调高上限不补分配、解绑，由 assistant-srv 单元测试覆盖（`biz/agent_suspend_test.go`）。

本地（2026-12-23）：3 条都能收集，没配 dev 时按前提跳过。还没在 dev、stg 跑。
