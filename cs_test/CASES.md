# 私人助理（专属客服）一期 · 流程与自测用例

依据：`docs-im/专属客服11-19/02-需求拆分与任务清单.md` 第 5 节的 35 条验收，以及第 2 节的任务编号。

状态说明：
- **自动（本地）**：已在本地 gateway + assistant-srv 上跑通
- **自动（离线）**：不需要服务，只依赖固定参考字节或仓库里的单元测试
- **自动（需环境）**：代码已写好，需要会员 token 或测试环境才能执行
- **单元入口**：已接入 `test_10_unit_repos.py`，需 `CS_RUN_UNIT=1` 才跑
- **候选单元**：仓库里已有相关 `_test.go` / `.test.js`，尚未逐条核对覆盖，需要补断言
- **待补**：还没有自动化
- **手工**：客户端（App、H5）或 UI 行为，只能人工核对

## 1. 验收条目对照

| 验收 # | 内容 | 任务 | 自测层 | 对应位置 | 状态 |
|---|---|---|---|---|---|
| 1、33、34 | 官方分类，客服号与私人助理分开 | A-1 | 客户端 | 手工（App） | 手工 |
| 2 | H5 未登录 | A-6 | 服务端 + 客户端 | `test_03_member_auth.py`（/cs/v1 未登录 401） | 自动（需环境）/ 手工（H5 提示） |
| 3 | 只打开不建会话 | S-2 | 黑盒 | `test_05`：summary 只读，两次调用 readSeq、unread 不变 | 自动（需会员 token） |
| 4、5 | 四种消息双向收发、超限拦截、坐席名固定 | S-2、S-5、S-9、A-3、F-4 | 黑盒 + 单元 | 发送走 im-gateway WS，未覆盖；候选 `sync-dm-im/assistant-srv/biz/acceptance_test.go` | 待补 |
| 6 | App、H5 历史一致，未读按账号，只有一条未结束接待 | S-6、S-7 | 黑盒 + 单元 | `test_05`：msg_by_seq 降序、maxSeq ≥ minSeq；候选 `assistant-srv/store/query_test.go` | 自动（需会员 token）/ 候选单元 |
| 7～11 | 分配、待接入、上下线 | S-3、B-5 | 黑盒（本地） | `test_02`：me、serving、pending、status 幂等写；候选 `biz/dispatch_test.go` | 自动（本地） / 候选单元 |
| 12 | 没有转接 | F-3 | 前端单元 | 候选 `sync-bi-web/.../CsConsole/__tests__/logic.test.js` | 候选单元 |
| 13、14 | 结束后新开接待；连续 10 分钟无消息自动结束 | S-4 | 单元 + 长时黑盒 | 候选 `biz/biz_test.go`；超时需要可注入时钟 | 待补 |
| 15、16、22 | 角色判断、绑定、校验 | B-1、B-3 | 黑盒（本地） | `test_01`（未登录、错误密钥拒绝）；`test_02`（配置读取）；绑定写入待补 | 自动（本地，读）/ 待补（写） |
| 17、18、30 | 会话记录字段、用户详情跳转、无导出 | B-9、B-11、F-6、F-7 | 黑盒 + 手工 | `test_02`：records 的 sessions 与 total；导出与跳转手工 | 自动（本地）/ 手工 |
| 19、20、21 | 解密查看、库内只有密文、附件地址鉴权 | P0-1、S-9、B-12、F-5 | 离线 + 单元 + 手工 | `test_04`：CsCipher 三字段原样保留（参考字节来自 protoc）；候选 `crypto-srv/handler/cs_stored_test.go` | 自动（离线）/ 手工（库内密文、附件） |
| 23、35 | 用户端名称、标题、不展示接入记录 | A-2、S-6 | 客户端 | 手工 | 手工 |
| 24～27 | 工作台布局、版本号、更早接待、只有进行中和待接入 | B-6、S-10、F-3 | 黑盒 + 前端单元 + 手工 | `test_02`：serving、pending、records；候选 `csCenter.test.js`；布局手工 | 自动（本地）/ 候选单元 / 手工 |
| 28、29 | 欢迎语、结束语多语言回退 | B-4、S-2、S-4 | 单元 + 黑盒 | 候选 `assistant-srv/conf` 与 biz；`csCenter/__tests__/mapping.test.js`（需核对回退逻辑） | 候选单元 / 待补黑盒 |
| 31 | 后台录音 | F-4 | 手工 | 手工 | 手工 |
| 32 | 顶部图标未读与提示音（弹窗开着这条时不响） | B-8、F-2 | 前端单元 + 手工 | 候选 `CsConsole/__tests__/logic.test.js`；提示音手工 | 候选单元 / 手工 |

## 2. 端到端流程（流程自测）

每条流程都要求：前置 → 步骤 → 预期 → 自动化状态。

### F1 会员首次发消息（对应 3、4、6、13）
- 前置：会员账号、客服在线 1 人、上限 ≥1
- 步骤：
  1. 会员只打开私人助理页 → 不建会话（`test_05` 已覆盖 summary 只读）
  2. 会员发第一条文字 → ACK 带 seq，新建接待，写欢迎语，触发分配（**发送走 im-gateway WS，待补**）
  3. 分配给在线客服 → 客服工作台出现进行中会话（`test_02` 读接口可查）
  4. 客服回复 → 会员收到下行（**WS，待补**）
  5. 会员已读上报 → 未读清零（**WS，待补**）
  6. 客服结束接待 → 写结束语；会员再发消息 → 新建接待（**待补**）
- 预期：同一时间只有一条未结束接待；历史按 seq 连续
- 状态：部分自动（只读步骤）；发送、下行、已读需要 WS 客户端

### F2 客服上下线与补分配（对应 7～11）
- 步骤：客服 A 上线 → 待接入有人则分配 → 有进行中接待时下线应被拒绝 → 结束后下线成功 → 上限调高时在线客服补分配
- 状态：上线/下线的幂等写已自动（`test_02`，需 `CS_ALLOW_WRITE=1`）；分配和拒绝下线需要会话数据，待补

### F3 超时自动结束（对应 13、14）
- 步骤：双方连续 10 分钟无新消息 → 进行中和待接入都自动结束 → 写结束语 → 操作日志记「超时」
- 状态：待补（需要可注入的时钟或测试环境缩短超时配置）

### F4 BI 断线重连补齐（对应 24～27）
- 步骤：客服工作台连接中断 → 期间会员发消息 → 重连 → 经 assistant-gateway 按 seq 补齐，不重复、不丢
- 状态：待补（前端 `connection.test.js` 候选；后端 WS 重放待确认）

### F5 附件（对应 19、20、21）
- 步骤：会员先上传后绑定 → 客服取下载地址（有接待权限）→ 无权限客服被拒 → 库内只有密文
- 状态：`/cs/v1/file/url` 未登录 401 可自动（待补用例）；其余待补

### F6 客服配置（对应 15、16、22、28、29）
- 步骤：绑定客服（只能选没有客服角色的账号）→ 编辑五语种昵称 → 解绑前校验无进行中接待 → 改欢迎语、结束语 → 查看最近操作
- 状态：读配置已自动（`test_02`，本地）；绑定、编辑、解绑待补

## 3. 单元自测清单（由 `test_10_unit_repos.py` 调用）

| 仓库 | 包 / 文件 | 说明 |
|---|---|---|
| sync-dm-im | `crypto-srv/handler/...` | 统一 TEA 转换、CsStoredToPlain / CsPlainToStored、CsToStored / CsStoredToUser |
| sync-dm-im | `http-gateway/handler/...` | /cs/v1 的鉴权、mute、msg/by_seq |
| sync-dm-im | `assistant-gateway/handler/...` | BI 登录、WS 登录、明文转换 |
| sync-dm-im | `assistant-srv/cryptoclient/...`、`assistant-srv/conf/...` | 公钥缓存、配置默认值 |
| sync-dm-im | `assistant-srv/biz/...`、`assistant-srv/store/...` | 需要 `CS_TEST_MONGO_URI`、`CS_TEST_REDIS_ADDR`，未配则跳过 |
| sync-bi-web | `src/views/csCenter/__tests__/*.test.js` | 映射函数 |
| sync-bi-web | `src/components/CsConsole/**/__tests__/*.test.js` | 连接层、消息、httpService、逻辑 |
| sync-bi-api | `admin/handler/cs_proxy/...` | 反代、内部 /me 校验；本地 `feature_live_2.27.0` 分支没有该目录，需检出含它的分支 |

## 4. 已知缺口

- 会员侧 /cs/v1 的 HTTP 接口已可用 protobuf 编解码，但要实际调用需要会员 token；本地没有 identify 服务，所以 `test_05` 和 `test_03` 在本地都会 skip。
- 发送、下行、已读是 WS（im-gateway），还没有 Python WS 客户端，F1 的步骤 2 以后才能自动化。
- 超时（10 分钟）需要时钟注入，黑盒不适合直接测。
- bi-api 反代层还没有在本地跑起来，`test_01`/`test_02` 的 bi 模式只能在测试环境跑。
- 写操作全部默认关闭，只在 `CS_ALLOW_WRITE=1` 时执行。
