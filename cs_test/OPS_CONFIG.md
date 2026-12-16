# 私人助理（专属客服）一期 · develop 环境部署配置清单（给运维）

范围：develop 环境首次部署私人助理需要的新增服务、已有服务的配置改动、基础设施准备和部署后检查。
依据：`sync-dm-im/docs/06-整体架构与接入方案.md` 第 9 节、各服务 `config.example.yaml`、代码里的配置结构、`sync-dm-im/Jenkinsfile_dev`。

> 文中 `<...>` 是需要运维按环境填写的值，没有写真实密钥。样例里的 `127.0.0.1` 都要改成 develop 环境地址。
> 标 **【待确认】** 的是代码或文档里还没有定论、需要运维或负责人给结论的项。

## 1. 部署内容一览

**新增 3 个进程**（都是 Go 服务，Dockerfile 在各自目录，镜像里读 `/data/config*.yaml`，入口 `/data/app`）

| 服务 | etcd 注册名 | 端口 | 配置文件 |
|---|---|---|---|
| assistant-srv | `go.micro.srv.im.assistantsrv` | 无对外端口（go-micro RPC） | `config.yaml` 或 `config-{DM_MODE}.yaml` |
| assistant-job | `go.micro.srv.im.assistantjob` | 无对外端口 | 同上 |
| assistant-gateway | `go.micro.srv.im.assistantgateway` | HTTP/WS `:3810`（`assistantGatewayHttp.addr`） | 同上 |

三个服务都用环境变量 `DM_MODE` 选择 `config-{DM_MODE}.yaml`，没设则读 `config.yaml`。
三个服务都可用环境变量 `HEALTH_PORT` 指定健康检查端口；只有 assistant-srv 可用 `PROMETHEUS_PORT` 暴露 `/metrics`。

**构建和部署要新建**（现有流水线里没有这三个服务）
- `Jenkinsfile_dev`、`Jenkinsfile_new-dev` 的服务选项（参数 `SELECTED_SERVICES` 的 `value`、环境变量 `ALL_SERVICES`）和 pod 名映射（`SERVICE_POD_MAP`）都没有这三个服务，要加进去或另建任务。
- 构建方式和现有服务一样：在服务目录 `make build`（产物名就是目录名），再 `docker build`。三个服务的 `go.mod` 用 `replace` 指向同仓库的 `../im-common` 和 `../../dm-common`，要在完整检出的仓库里构建。
- 要新建 ECR 仓库和 EKS 部署；配置文件按 crypto-srv 现在的方式提供（Dockerfile 都是 `COPY config*.yaml ./`）。

**已有服务要更新版本或加配置**

| 服务 | 所在仓库 | 要做什么 |
|---|---|---|
| encrypt-srv、user-srv | sync-dm-api | 新增私人助理统一 TEA 密钥；user-srv 加配置 `assistant.key_uid`，并先建表 |
| crypto-srv | sync-dm-im | 新增 CsStoredToPlain、CsPlainToStored 等接口；加配置 `assistant.key_uid` |
| bi-api（admin） | sync-bi-api | 必须用 develop 构建（含 `cs_proxy`）；加配置 `AssistantGatewayCfg`；客服 WS `/admin/cs/ws` 要能过代理，见 4.6 |
| http-gateway | sync-dm-im | 新增 `/cs/v1/summary`、`/cs/v1/msg/by_seq`、`/cs/v1/key`、`/cs/v1/mute` |
| im-gateway（**develop 只发 WS**） | sync-dm-im | 新增 `0x7000`～`0x70ff` 命令路由；订阅 `TopicGatewayAssistant`；gate 门槛表更新。develop 只有 WS 网关（`websocket_main`）；上 stg 时 `tcp_main` 也要发，见 4.7 |
| apush、ipush | sync-dm-im | 识别 `CS_ASSISTANT_MSG`（会员不在会话页的推送，本次自测不覆盖，可后发） |
| bi-web | sync-bi-web | 客服工作台前端（API 自测不需要，手工验收需要）。测试环境用 `build:test` 构建，`.env.development` 里要有 `VITE_CS_MOCK = 'false'`，否则工作台显示假数据，见 4.8 |

http-gateway、im-gateway、apush、ipush 没有私人助理要加的配置项，只依赖 etcd 服务发现和 Kafka topic，更新版本即可。

## 2. 必须保持一致的配置（最容易出错）

| 项 | 要一致的地方 | 值 |
|---|---|---|
| 私人助理业务 uid | user-srv `assistant.key_uid`、crypto-srv `assistant.key_uid`、assistant-srv `cs.key_uid` | **10000**。上线后不得修改。不能用 10001（登录流程对 10001 有特殊处理）。assistant-srv 的样例和 user-srv 的代码注释都已写明固定 10000（dm-api 已定） |
| 内部密钥 | assistant-gateway `admin.internalToken`、bi-api `AssistantGatewayCfg.InternalToken` | 运维生成随机串，两边相同；不要写进日志 |
| 接待超时 | assistant-srv `cs.session.timeout`、assistant-job `job.session_timeout` | 都是 `10m` |
| Mongo 库 | assistant-srv `mongo.database`、assistant-job `mongo.database` | `assistantSrv`，两个服务连同一个库 |
| Redis | assistant-srv `redis`、assistant-job `redis` | 同一实例，键前缀 `cs:`，任务锁键 `cs:lock:*` |
| etcd | 所有服务 | 同一个 etcd 集群，否则服务发现不到 |
| Kafka | assistant-srv、assistant-gateway、im-gateway | 同一个 Kafka 集群（assistant-job 的配置里有 `kafka` 段，但代码没用到，不用为它开权限） |
| 互相指向的地址 | assistant-gateway `admin.biApiAddr` → bi-admin；bi-api `AssistantGatewayCfg.Addr` → assistant-gateway | 两个方向都要配通 |
| 附件身份池和桶 | assistant-gateway `upload`、同环境 dm-api 的 `AwsInfo` | 身份池、`developerProviderName`、`region`、`uploadPrefix`、图片/语音/文件/视频四个桶和 `dnsPoint` 都照抄 dm-api，BI 传的附件才和会员在同一批桶、同一个域名下 |

## 3. 基础设施准备（先于所有服务发布）

### 3.1 MySQL（sync-dm-api 的库）

在发布 user-srv 之前执行 `sync-dm-api/user-srv/sql/assistant_tea_keys.sql`。只新建表 `assistant_tea_keys`，不影响现有表，可重复执行（`CREATE TABLE IF NOT EXISTS`）。

### 3.2 MongoDB（assistant-srv、assistant-job 用）

- 必须是**副本集**，且事务可用（取号、写消息、建接待在同一个事务里）。
- 新库 `assistantSrv`，新账号需要读写权限，并能建集合和索引（assistant-srv 启动时 `EnsureSchema` 自动建集合和索引）。
- 连接串形如 `mongodb://<账号>:<密码>@<host1>:27017,<host2>:27017/?replicaSet=<副本集名>`。
- 版本至少 4.0（副本集事务从 4.0 开始）。assistant-srv 用的驱动是 v1.17.4，本地单元测试用 MongoDB 9.0.8 副本集跑通。**【待确认】** develop 实际的 Mongo 版本。

### 3.3 Redis

复用现有实例，不需要新建实例。键前缀 `cs:`，包括分布式锁和限流。

### 3.4 Kafka topic

| topic | 生产者 | 消费者 | 消费组 | 必须提前建 |
|---|---|---|---|---|
| `go.micro.topic.assistant.dispatch` | assistant-srv | assistant-srv | `im.assistant.srv.dispatch`（共享，同一事件只一个实例处理） | **是**：内部分发固定走这个 topic，assistant-srv 启动就订阅，订阅失败会导致启动失败 |
| `go.micro.topic.imgateway.assistant` | assistant-srv | im-gateway | 按 im-gateway 现有订阅方式 | 是 |
| `go.micro.topic.assistant.agent` | assistant-srv | assistant-gateway | `im.assistant.gateway.<instanceId>`（每实例独立，等价广播） | 是 |

- dispatch topic 建议：分区数与 assistant-srv 实例数同量级或更多（默认 6），保留 1 天以上即可。同一用户的事件按 `userId` 落同一分区。
- 另外两个 topic 的规格**【待确认】**，建议参照现有 `TopicGatewayMsg` 的规格。
- 消费组不需要预先创建，第一次订阅时由 broker 自动建。
- 如果环境不想手工建 dispatch topic，可以把 assistant-srv 的 `cs.dispatch.ensure_topic` 设为 `true`，让服务启动时自己建（需要 Kafka 账号有 Describe 权限，不存在时还要有 Create 权限）。
- 以上 topic 名称在代码里是固定常量（`im-common/name/topic.go`），文档里写的「待 O3 确认」指的是运维登记，不是可以在配置里改名。

## 4. 各服务配置

### 4.1 assistant-srv（新增，`config.yaml`）

```yaml
release: false                 # develop 可保持 false；生产改 true

log:
  level: info                  # develop 可用 debug
  file: ./app.log
  rotationTime: 24
  maxAge: 1

etcd:
  addrs:
    - "<etcd-host>:2379"

kafka:
  addrs:
    - "<kafka-host>:9092"

trace:
  addr: ""

mongo:
  uri: "mongodb://<账号>:<密码>@<mongo-host>:27017/?replicaSet=<副本集名>"
  database: assistantSrv
  maxPoolSize: 50

redis:
  hostname: "<redis-host>"
  hostport: "6379"
  password: "<密码，没有则留空>"
  maxIdleConns: 1024
  maxOpenConns: 0
  maxLifeTime: 100

micro:
  registerTTL: 3
  registerInterval: 1
  version: "latest"

cs:
  key_uid: 10000               # 必须是 10000，与 user-srv、crypto-srv 一致；为 0 时拒绝发送消息
  session:
    timeout: 10m
  drain:
    batch: 50
  dispatch:                    # 内部分发固定走 Kafka，没有 mode 这一项
    max_attempts: 3
    retry_interval: 200ms
    tip_repair_after: 30s
    ensure_topic: false        # topic 由运维创建时保持 false
    partitions: 6              # 以下三项只在 ensure_topic: true 创建时生效
    replication_factor: 1
    retention: 24h
  history:
    page_size: 30
  limit:
    text_cipher_bytes: 16384
    thumb_bytes: 65536
    voice_seconds_max: 60
    send_per_window: 20
    send_window: 10s
  focus:
    ttl: 90s
  push:
    text: "你收到一条客服消息"
    image: "[图片]"
    file: "[文件]"
    voice: "[语音]"
    video: "[视频]"
```

必改项：`etcd.addrs`、`kafka.addrs`、`mongo.uri`、`redis.*`；`cs.key_uid` 确认是 10000。其余用默认值。
内部分发固定走 Kafka（2026-12-10 sync-dm-im `b90c78b` 起去掉了 `cs.dispatch.mode`）。旧配置里留着 `mode: inline` 或 `mode: kafka` 都不影响（这一项会被忽略），可以删掉。
环境变量（可选）：`PROMETHEUS_PORT`（`/metrics` 端口）、`HEALTH_PORT`（健康检查端口）、`DM_MODE`。

### 4.2 assistant-job（新增，`config.yaml`）

```yaml
release: false

log:
  level: info
  file: ./app.log
  rotationTime: 24
  maxAge: 1

etcd:
  addrs:
    - "<etcd-host>:2379"

kafka:
  addrs:
    - "<kafka-host>:9092"

trace:
  addr: ""

mongo:
  uri: "mongodb://<账号>:<密码>@<mongo-host>:27017/?replicaSet=<副本集名>"   # 与 assistant-srv 同一个库
  database: assistantSrv
  maxPoolSize: 20

redis:
  hostname: "<redis-host>"
  hostport: "6379"
  password: "<密码，没有则留空>"
  maxIdleConns: 10
  maxOpenConns: 0
  maxLifeTime: 100

micro:
  registerTTL: 3
  registerInterval: 1
  version: "latest"

job:
  timeout_scan_interval: 30s
  drain_interval: 30s
  reconcile_interval: 5m
  session_timeout: 10m         # 与 assistant-srv 的 cs.session.timeout 保持一致
  lock_lease: 2m
```

必改项：`etcd.addrs`、`kafka.addrs`、`mongo.uri`、`redis.*`。

### 4.3 assistant-gateway（新增，`config.yaml`）

```yaml
release: false

log:
  level: info
  file: ./app.log
  rotationTime: 24
  maxAge: 1

assistantGatewayHttp:
  addr: ":3810"

etcd:
  addrs:
    - "<etcd-host>:2379"

kafka:
  addrs:
    - "<kafka-host>:9092"

trace:
  addr: ""

micro:
  registerTTL: 3
  registerInterval: 1
  version: "latest"

admin:
  instanceId: ""               # 留空则启动时随机生成，用于独立消费组 im.assistant.gateway.<instanceId>
  internalToken: "<运维生成的随机串>"   # 必填：为空时除 ping 外全部拒绝；与 bi-api 的 AssistantGatewayCfg.InternalToken 相同
  biApiAddr: "http://<bi-admin 地址>:<端口>"   # 必填：为空时客服 WS 登录一律失败；形如 http://bi-admin:8094

# BI 客服发附件的临时凭证（POST /cs/admin/v1/file/credentials），照 dm-api 的 upload_credentials 走 Cognito 身份池
upload:
  accessKeyId: "<调 Cognito 的密钥 ID>"   # 只需对这个身份池的 cognito-identity:GetOpenIdTokenForDeveloperIdentity 权限；和 secretKey 都留空时用 pod 默认角色。不要复用 dm-api 那把，不要写进日志
  secretKey: "<密钥>"
  identityPoolId: "<同环境 dm-api 的 AwsInfo.IdentityPoolId>"   # 形如 REGION:GUID
  developerProviderName: "<同环境 dm-api 的 AwsInfo.DeveloperProviderName>"
  region: "<dm-api 的 AwsInfo.CognitoRegion，没配时取 AwsInfo.RegionID>"
  uploadPrefix: "<同环境 dm-api 的 AwsInfo.UploadPrefix>"
  identity: ""                 # 留空，默认 10000（私人助理虚拟用户）
  buckets:                     # 单聊用的桶，在 dm-api 的 AwsInfo.EndpointConf 里；bucket 和 dnsPoint 要么都填要么都不填
    image:
      bucket: "<单聊图片桶>"
      dnsPoint: "<该桶的 cdnpoint，没有就用 endpoint，原样照抄含 https://>"
    voice:
      bucket: "<单聊语音桶>"
      dnsPoint: "<同上>"
    file:
      bucket: "<单聊文件桶>"
      dnsPoint: "<同上>"
    video:                     # 2026-12-11 起 BI 也能发视频
      bucket: "<单聊视频桶>"
      dnsPoint: "<同上>"
```

必改项：`etcd.addrs`、`kafka.addrs`、`admin.internalToken`、`admin.biApiAddr`、`upload` 段。
`upload` 段：`identityPoolId`、`developerProviderName`、`region`、`buckets` 任一没配，或某个桶只填了 `bucket`、`dnsPoint` 中的一项，启动日志会打 `upload credentials disabled` 和原因，凭证接口返回 50301（BI 发附件提示「附件上传暂不可用」），文字消息和其他接口不受影响；只有 `video` 没配时只影响视频。取值细节、Cognito 密钥两种给法见 sync-dm-im `docs/2026-12-09-私人助理-dev运维协助（附件凭证与监控）.md` 第一节。BI 在浏览器里真正上传、下载附件，还要四个桶的 CORS 放行 BI 域名（附件待办 O-3）。
多实例部署时每个实例的消费组独立，`instanceId` 留空即可，不要给多个实例配成同一个值。
路由前缀：HTTP `/cs/admin/v1/*`，WS 同进程；对外只让 bi-api 访问它，不要直接暴露到公网。

### 4.4 crypto-srv（已有服务，新增配置段）

在现有 `config.yaml` 增加：

```yaml
assistant:
  key_uid: 10000               # 与 user-srv、assistant-srv 一致；不配（0）时 CsStoredToPlain、CsPlainToStored 返回失败，启动日志有 warn
```

crypto-srv 取统一 TEA 密钥的来源是 user-srv 的 `assistant_tea_keys` 表（经 encrypt-srv 解密），所以 4.5 必须先完成。

### 4.5 user-srv（sync-dm-api，已有服务，新增配置段）

在 user-srv 配置里增加：

```yaml
assistant:
  key_uid: 10000               # 固定 10000，上线后不得修改；0 表示未启用
```

- 配置后 user-srv 启动时会**幂等**地为这个虚拟账号创建 RSA 密钥和统一 TEA 密钥（多实例并发启动只有一个写成功，其余以库里的为准）。
- 10000 不是真实账号，`users` 表里没有这一行，这是正常的。
- **发布前先确认** develop 的 `users` 表里没有 `id = 10000`。如果有，初始化报 `assistant key uid is occupied by a real user`，不会重试，需要人工处理。
- 依赖：先执行 `assistant_tea_keys.sql`，并先发布含新接口的 encrypt-srv，再发布 user-srv。
- 初始化在后台跑，最多试 6 次（间隔 10、20、30、40、50 秒，约 2.5 分钟），之后打 `assistant keys init gave up` 放弃。表没建或 encrypt-srv 没就绪导致放弃时，补好后**重启 user-srv** 即可。

### 4.6 bi-api（admin，已有服务，新增配置段）

在 `admin/config-*.yaml` 增加（键名 `AssistantGatewayCfg`）：

```yaml
AssistantGatewayCfg:
  Addr: "http://<assistant-gateway 地址>:3810"   # 为空则不转发，/cs/admin/v1 返回「客服服务未配置」
  InternalToken: "<与 assistant-gateway 的 admin.internalToken 相同>"   # Addr 非空时必填，不要写进日志
  TimeoutSec: 30                                   # 等待 assistant-gateway 响应头的超时，秒
```

- 必须用 sync-bi-api 的 **develop** 构建（含 `admin/handler/cs_proxy`），否则 `/admin/cs/*` 返回 404。
- 路由（三条）：
  - `/admin/cs/admin/v1/*`：HTTP 反代到 assistant-gateway 的 `/cs/admin/v1/*`，先校验 BI 登录。
  - `/admin/cs/ws`：客服工作台的 **WebSocket**，转到 assistant-gateway 的 `/cs/admin/v1/ws`。浏览器连的是 `wss://<bi-admin 域名>/admin/cs/ws`。
  - `/admin/cs/internal/v1/me`：供 assistant-gateway 核对 BI 登录态（带内部密钥）。
- **bi-admin 前面的 nginx、Cloudflare 要支持 WebSocket**：`/admin/cs/ws` 要转发 `Upgrade`、`Connection` 头；前端每 25 秒 ping 一次，assistant-gateway 75 秒收不到帧才断开，所以代理的读超时不要低于 60 秒（nginx 默认 60 秒正好够）。
- 谁是客服：由超级管理员（BI 账号 `IsSupperAdmin = 1`）在「客服配置」里绑定，存在 assistant-srv；`/cs/admin/v1/config/*` 只认超级管理员。服务端不看 BI 角色。
- 顶栏客服图标由服务端决定，不看 BI 角色：账号被超级管理员绑定为客服后，`GET /me` 才有数据，没绑定返回 40301，前端据此隐藏图标（`sync-bi-web/src/utils/csRole.js`）。原来按 BI 角色或权限判断，但 BI 登录接口不返回角色标识，`user.roles`、`user.permissions` 一直是空数组，正式环境图标永远不会出现，所以改了（任务 B-1）。
- 菜单（任务 B-1，2026-12-07）：一级菜单「客服中心」下有「会话记录」（`records`）和「客服配置」（`config`）。DEV 已通过 BI 菜单管理配置好（菜单 ID 408、409、410），并新增角色「客服」（ID 314，只含客服中心和会话记录）。**stg、生产要执行 bi-api 仓库 `docs/sql/2026-12-07-cs-center-menu.sql`**（Archery，实例 app、库 admin，和其他 `docs/sql/` 文件一样）：它按 path 和角色名查找，不写死 ID，可重复执行；会给 `admin` 角色追加这三个菜单。其他角色需要看到「客服中心」，在 BI 角色管理里勾选，重新登录后生效（菜单在登录时缓存）。
- 「客服配置」菜单只给超级管理员或管理角色，客服角色不要勾：`/cs/admin/v1/config/*` 服务端只认超级管理员，普通客服打开会返回 40305。顶栏的客服工作台不在菜单里。

### 4.7 im-gateway、http-gateway、apush、ipush

没有新增必填配置键。更新到对应版本即可：
- im-gateway：`0x7000`～`0x70ff` 路由到 assistant-srv，订阅 `go.micro.topic.imgateway.assistant`。需要确认它所用的 Kafka 账号对这个 topic 有读权限。
- **develop 只发 WS 网关**（2026-12-04 定）：develop 环境只有 `im-gateway/websocket_main`（Jenkins 的 im-gateway 任务，镜像 `websocket`），没有 TCP 网关，这次只更新它。App、H5 测试包都走 WS（客户端已确认私人助理走 WS 长连接，TCP 已取消）。
- **stg 两个进程都要发**：stg 有 TCP 网关，上 stg 时 `im-gateway/tcp_main` 和 `websocket_main` 一起更新，TCP 路径在 stg 验证（代码侧已有 im-gateway 单元测试覆盖）。
- 版本门槛：私人助理下行命令（`0x7002`、`0x7004`、`0x7006`、`0x7008`、`0x7009`；0x7009 于 2026-12-09 补进门槛表）有 App 版本门槛（超签和通配渠道 2.32.0（2026-12-14 起，原 2.31.0），上架渠道 1.5.6，以 `im-common/gate` 的门槛表为准）。门槛写在代码里，随 im-gateway 版本发布。
- **不要在 BI 的版本门槛配置（`app.im_feature_gate`）里配这 5 个命令**：某个命令只要配了任意一行，代码里该命令按渠道分的门槛就整体不用了（`im-common/gate/gate.go`）。
- http-gateway：`/cs/v1/*` 用 Protobuf，登录态沿用现有 `Authorization: <token>:<userId>`。

### 4.8 bi-web（客服工作台）

- 测试环境用 `npm run build:test`（`--mode development`，读 `.env.development`），stg 用 `build:stage`（读 `.env.staging`）。
- 非生产环境只有 `VITE_CS_MOCK = 'false'` 时工作台、会话记录、客服配置才走真实接口，没设就是假数据。两个文件里已经加上（sync-bi-web `feature/personal_assistant_new`，已在 develop），运维不用另配；构建时如果用自己的 env 文件覆盖，要保留这一项。
- 接口和 WS 地址都取 `VITE_APP_BASE_API`（测试环境 `https://api-http.baxir4.com/admin`），WS 是把它换成 `wss://` 再加 `/cs/ws`。

## 5. 发布顺序

0. 流水线：三个新服务加进 Jenkins、建 ECR 仓库和 EKS 部署（第 1 节）。
1. 准备基础设施：MySQL 建表、Mongo 库和账号、三个 Kafka topic（3.1～3.4）；确认 `users` 表没有 `id = 10000`。
2. sync-dm-api：encrypt-srv → user-srv（先建表；配置 `assistant.key_uid: 10000`）。看到 `assistant keys init finished, uid=10000` 再往下。
3. crypto-srv（新接口，配置 `assistant.key_uid: 10000`）。
4. assistant-srv、assistant-job。
5. apush、ipush（可选，推送）。
6. assistant-gateway（带 `upload` 段，要先于 bi-web）；bi-api（develop 构建 + `AssistantGatewayCfg`）；bi-admin 域名的 nginx、Cloudflare 放通 `/admin/cs/ws` 的 WebSocket。
7. bi-web（develop 构建，`build:test`）。
8. http-gateway（`/cs/v1`）。
9. im-gateway 的 WS 网关 `websocket_main`（最后发，放开会员入口）。develop 没有 TCP 网关；上 stg 时 TCP、WS 两个一起发。

## 6. 部署后检查

| # | 检查 | 期望 |
|---|---|---|
| 1 | etcd 中有 `go.micro.srv.im.assistantsrv`、`go.micro.srv.im.assistantjob`、`go.micro.srv.im.assistantgateway` | 都有节点，地址是实例可达的地址（容器或多网卡时注意注册的是哪个 IP） |
| 2 | assistant-srv 启动日志 | 无订阅 dispatch topic 失败、无 Mongo 连接失败；`cs.key_uid` 不为 0 |
| 3 | crypto-srv 启动日志 | 没有 `assistant.key_uid not configured` 的 warn |
| 4 | user-srv 启动日志 | 有 `assistant keys init finished, uid=10000`；没有 `gave up`、`occupied by a real user`；`assistant_tea_keys` 表里 `key_uid=10000` 有且只有 1 行 `is_current=1` |
| 5 | Mongo `assistantSrv` 库 | 自动建出集合和索引（`assistantSession`、`assistantAgent`、`assistantMsg_0`～`assistantMsg_19` 等） |
| 6 | `GET http://<assistant-gateway>:3810/cs/admin/v1/ping`，不带头 | 返回成功，说明服务在跑（不带内部密钥访问其他接口会被拒，并打一条 warn） |
| 7 | assistant-gateway 附件凭证 | 启动日志没有 `upload credentials disabled`；用已绑定客服的 BI 账号调 `POST /admin/cs/admin/v1/file/credentials`，请求体 `{"kind":"image"}`，返回 `code: 0`（返回体里有临时密钥，不要外传）。自测 `test_13` 四条凭证用例从跳过变成通过 |
| 8 | `GET https://<bi-admin>/admin/cs/admin/v1/me`，不带登录态 | 返回鉴权失败（不是 404），说明 `cs_proxy` 路由已挂上 |
| 9 | `GET https://<bi-admin>/admin/cs/ws`，普通请求不带 `Upgrade` 头 | 返回 400 一类的握手错误（不是 404），说明 WS 路由已挂上并能转到 assistant-gateway |
| 10 | `POST https://<http-gateway>/cs/v1/key`，不带 Authorization | 返回 401，说明路由已挂上 |
| 11 | 用超级管理员登录 BI，在 `#/csCenter/config` 绑定一个客服（或调 `POST /admin/cs/admin/v1/config/agents`），该客服在工作台上线 | `GET /admin/cs/admin/v1/me` 返回 `status=1`、`capacity` 大于 0 |
| 12 | 客服打开 BI 工作台 | 浏览器开发者工具里 `/admin/cs/ws` 状态 101，停留 2 分钟不断开；工作台顶部没有「模拟来消息」「模拟新会话」，会话记录、客服配置页没有「当前是假数据」提示（有就是 bi-web 还在用假数据） |
| 13 | App 或 H5 走 WS 登录 | 能收到客服回复（0x7004），说明 WS 网关已更新。develop 没有 TCP 网关，TCP 在 stg 验证 |
| 14 | 自测 | 本仓库 `cs_test/` 的 test_01～07，说明见 `README.md` |

## 7. 待运维或负责人确认

1. develop 的 MongoDB 版本，是否副本集、事务是否可用，以及新库账号（文档里的 O1）。
2. 三个 topic 的规格，以及 Kafka 账号对这些 topic 的权限（文档里的 O3）。
3. 三个新服务的 Jenkins 任务、ECR 仓库、EKS 部署由谁建。
4. 「客服中心」菜单和「客服」角色：DEV 已配好，stg、生产由谁在 Archery 上执行 bi-api 的 `docs/sql/2026-12-07-cs-center-menu.sql`（任务 B-1，见 4.6）。develop 自测不受影响。
5. 自测网络：会员侧用例（test_03、05、07）要连测试环境的 http-gateway 和 im-gateway。如果跑用例的机器访问这些域名被 Cloudflare 拦截，需要加白名单或走 VPN（2026-12-04 从开发 Mac 访问 bi-admin 域名是通的）。
6. 生产环境的监控和告警（`/metrics` 抓取、待接入堆积、drain 失败、下行投递失败告警）不在这次 develop 自测范围内，上线前另行配置。
