# 安全报告 r3（2026-12-24）dev 自测

验证 dm-im、open-api 两个仓库这一轮的修复在 dev 上是否生效。脚本在分支 `fix/im-security-r3-test`，不向 main 提交或推送。

- 要部署的代码：dm-im `develop@6951123`、open-api `develop@b2fec4b`，或之后包含它们的版本。**代码合进 develop 不等于已部署**，部署版本以 Jenkins 发布记录为准。
- `identity` 套件测的是最后补的 5 处，跑之前 dev 要重新部署 `channel-srv`、`channel-job`、`group-job`、`signal-srv` 这 4 个服务。
- 本机只跑过内存假服务的单测，没有连过 dev；能不能算通过，以云主机跑出来的报告为准。

## 测什么

| 套件 | 场景 | 通过的标准 |
| --- | --- | --- |
| im | `group_own_cancel`、`group_owner_cancel` | 群消息发出后立刻撤回（本人撤、群主撤）能成功，不被误拒 |
| im | `group_forged_cancel` | B 在包里冒充 A 撤 A 的消息，消息还在 |
| im | `chat_cancel`、`chat_edit` | 单聊发出后立刻撤回、编辑能成功，不被误拒 |
| im | `chat_unknown_cancel` | 撤回一条不存在的消息被明确拒绝 |
| im | `robot_identity` | 给机器人发消息时冒充 B，服务端仍认定发送者是 A |
| im | `device_list`（v1、v2） | 填 B 的账号查设备，只返回 A 自己的 |
| im | `kick_other_uid`、`kick_missing_uid`（v1、v2） | 踢 B 的设备或不填账号，返回 403，双方设备都还在线 |
| im | `channel_nonmember`（v1、v2） | 非成员读不到频道的 @ 索引和操作消息 |
| identity | `channel_own_cancel`、`channel_admin_cancel` | 超级群消息发出后立刻撤回（本人撤、管理员撤）能成功，对方在线能收到 |
| identity | `channel_forged_cancel` | 普通成员 B 冒充 A 撤 A 的消息，普通撤回和管理员撤回两个命令都返回无权限，消息不变，也没有推送 |
| identity | `channel_own_edit`、`channel_admin_edit` | 编辑能成功；包里冒充 A，存下来和推出去的发送者仍是原消息的发送者 |
| identity | `channel_forged_edit` | B 编辑 A 的消息返回无权限，消息不变，也没有推送 |
| identity | `group_edit_own` | B 编辑自己的群消息、内层冒充 A，A 收到的推送和离线记录里仍是 B 和 B 的那条消息 |
| identity | `group_edit_other` | B 编辑 A 的群消息，A 收不到推送，离线记录不变 |
| identity | `call_token_agora`、`call_token_livekit`（v1、v2） | 单聊拿群 ID 当频道名取不到 token；正常单聊和群通话照常能取到 |
| identity | `read_sync_channel`、`read_sync_call` | A 的 PC 端发已读同步、包里填 B，只有 A 的网页端收到通知，B 收不到 |
| openapi | `login_same_error` | 账号不存在和密码错误，返回的提示完全一样 |
| openapi | `login_lock` | 同一账号连错 10 次后，第 11 次被限制（用随机的不存在账号，不会锁真实账号） |
| openapi | `session_binding` | A 的登录态换成 B 的开发者 ID，或不带登录态，都被拒 |
| openapi | `app_read`、`app_write` | 读、改、删别人的小程序数据都被拒，别人的数据不变 |
| openapi | `bot_portal` | 后台看不到、改不了别人的机器人 |
| openapi | `bot_openapi` | 对外接口用自己的身份操作别人的机器人被拒 |
| openapi | `removed_routes` | `test1`、`test2` 两个测试接口已删除 |

im 共 15 项，identity 共 14 项，openapi 共 8 项。另外要重跑旧套件 44、85、86，确认这轮改动没有弄坏上一轮的修复。

这些**不在脚本里**，报告里不能写成已通过：超级群入群回执只认登录身份（没有业务回包，写的表也没有接口能查，只有 Go 单测）、cash 回调的商户校验（这部分没进 develop）、日志脱敏、pprof、并发和内存类问题（只有 Go 单测）、影响业务待确认的那些项。

## 准备

配置放在 git 忽略的 `.security/im-r3.env`，一份文件供下面所有命令使用。已有 `.security/im-p2.env` 的话，前半部分可以直接复制过来。值里有 `#` 或空格时用单引号括起来。

```dotenv
IM_SECURITY_ENV=dev
IM_SECURITY_DEPLOYMENT=dm-im-6951123_open-api-b2fec4b
IM_SECURITY_HTTP_BASE_URL=
IM_SECURITY_WS_URL=
IM_SECURITY_USER_ID=
IM_SECURITY_TOKEN=
IM_SECURITY_USER_ID2=
IM_SECURITY_TOKEN2=
IM_SECURITY_CLIENT_TYPE=2
IM_SECURITY_TIMEOUT=10
IM_SECURITY_APP_VERSION=9.9.9
IM_SECURITY_CHANNEL_ID=
IM_SECURITY_R3_CHANNEL_ID=
IM_SECURITY_P2_GROUP_ID=
IM_SECURITY_P2_GROUP_OWNER_UID=
IM_SECURITY_P2_OTHER_GROUP_ID=
IM_SECURITY_P2_MAX_FRAME_BYTES=
IM_SECURITY_P2_CMD_LIMIT_RATE=
IM_SECURITY_P2_CMD_LIMIT_CLOSE=0
OPEN_SECURITY_BASE_URL=
OPEN_SECURITY_ACCOUNT=
OPEN_SECURITY_PASSWORD=
OPEN_SECURITY_ACCOUNT2=
OPEN_SECURITY_PASSWORD2=
```

- **A（USER_ID）和 B（USER_ID2）**：两个专用测试账号，互为好友，token 有效。跑之前把两个账号的 App、PC、网页都正常退到离线；已读同步那两项会用 A 的身份建一条 PC 端连接，A 的 PC 端在线会被顶下线。
- **普通群 `P2_GROUP_ID`**：A 是群主，`P2_GROUP_OWNER_UID` 就填 A 的 UID；B 是普通成员。
- **另一个普通群 `P2_OTHER_GROUP_ID`**：A、B 都在里面，只有旧套件 85 的跨群项用。不填则那一项受阻。
- **频道 `CHANNEL_ID`**：A 是成员，能发言、能 @所有人；**B 不是成员**。
- **另一个超级群 `R3_CHANNEL_ID`**：只有 identity 套件用。**A 是群主或管理员，B 是普通成员**，没有禁言，没开限时消息，除 A、B 外最好没有别人。不能和 `CHANNEL_ID` 填同一个。以前跑 42 套件用的频道 R（`IM_SECURITY_IDENTITY_CHANNEL_ID`）如果 A 是管理员、B 不是，可以直接填它。
- **`P2_MAX_FRAME_BYTES`、`P2_CMD_LIMIT_RATE`**：只有旧套件 86 用，照 dev 的 im-gateway 实际配置填 `maxFrameBytes`（没配时是 8388608）和 `cmdLimitRate`，不要猜。
- **`P2_CMD_LIMIT_CLOSE`**：对应 im-gateway 的 `cmdLimitClose`。现在默认不开，超限只记日志、不断开连接，填 0；dev 打开了才填 1。
- **open-api 两个账号**：属于不同开发者，状态正常，名下各至少有一个小程序。`OPEN_SECURITY_BASE_URL` 填 dev 开放平台服务的根地址，后台接口和对外接口是同一个服务。

## 运行

按顺序一条一条跑，每条都会生成新的报告目录：

```bash
python -m im_test.run_security_r3 --env-file .security/im-r3.env --suite im --allow-test-writes --fixtures-confirmed
```

```bash
python -m im_test.run_security_r3 --env-file .security/im-r3.env --suite identity --allow-test-writes --fixtures-confirmed
```

```bash
python -m im_test.run_security_r3 --env-file .security/im-r3.env --suite openapi --allow-test-writes --fixtures-confirmed
```

旧套件回归：

```bash
python -m im_test.run_security_44_45 --env-file .security/im-r3.env --suite 44 --allow-test-writes --fixtures-confirmed
```

```bash
python -m im_test.run_security_p2 --env-file .security/im-r3.env --suite 85 --version v1 --allow-test-writes --fixtures-confirmed
```

```bash
python -m im_test.run_security_p2 --env-file .security/im-r3.env --suite 85 --version v2 --allow-test-writes --fixtures-confirmed
```

```bash
python -m im_test.run_security_p2 --env-file .security/im-r3.env --suite 86 --transport ws --allow-test-writes --fixtures-confirmed
```

r3 的单个场景可以加 `--case`，例如 `--suite im --case kick_other_uid`。

退出码：0 = 全部通过；1 = 有失败；2 = 有跳过、缺配置或报告不完整。**跳过不算通过。**

## 会留下什么

- im：约 6 条群消息、2 条单聊消息、2 条频道消息（内容是 `im-security-r3`），不清理。机器人那一项用不存在的机器人 ID，不会打扰真实机器人。
- identity：`R3_CHANNEL_ID` 里 8 条消息（其中 2 条会被撤回、2 条会被编辑），普通群里 4 条消息，内容都以 `im-security-r3` 或 `im-security-v85` 开头，不清理。通话只取 token，不会让对方响铃；已读同步用随机标记，不会改动真实消息的已读状态。
- openapi：临时建 1 个小程序模块（未启用）和 3 个机器人，名字都以 `im-security-r3-` 开头，跑完自动删除。没删掉时报告会给出 ID，需要人工删。
- 正常情况下不会踢掉任何设备。如果 `kick_*` 失败，说明服务端还是旧逻辑，**A 或 B 的登录可能已经失效**，后面的用例会跟着受阻，要先确认部署再重新登录。

## 结果怎么看

| 现象 | 先查什么 |
| --- | --- |
| `group_own_cancel` 等报「对照消息没有出现」 | group-srv、group-job 是否都已部署，不是撤回的问题 |
| 刚发就撤回报业务码不符 | 单聊看 msg-srv、msg-job，群看 group-srv、group-job 是否是新版本 |
| `kick_*` 报「未明确拒绝」 | http-gateway 是否是新版本 |
| `channel_nonmember` 失败 | channel-srv、channel-pull-server、http-gateway 是否是新版本 |
| `channel_own_*`、`channel_admin_*` 报被拒绝或没有生效 | channel-srv、channel-job 是否都是新版本；A 是不是管理员 |
| `channel_forged_*` 报「没有返回无权限」 | channel-srv 是否是新版本；B 是不是被设成了管理员 |
| `channel_forged_*` 报「对照消息没有入库」 | channel-job 是否正常，不是撤回或编辑的问题 |
| `group_edit_*` 失败 | group-job 是否是新版本 |
| `call_token_*` 报「仍然拿到了 token」 | signal-srv 是否是新版本 |
| `call_token_*` 报正常通话拿不到 token | A、B 是否互为好友，都在 `P2_GROUP_ID` 里 |
| `read_sync_channel` / `read_sync_call` 失败 | 分别看 channel-srv / signal-srv 是否是新版本 |
| 报「登录后设备列表里没有本次连接」 | A 或 B 是否在别处登录，把连接顶掉了 |
| openapi 多数用例失败 | open-gateway 是否是新版本，地址是否填对 |
| `bot_openapi` 返回 10015 | 开发者账号状态不正常，换一个正常的账号 |
| 登录返回 5012 | 这个账号 15 分钟内错了太多次，等过了再跑 |

## 本地单测（不连环境）

```bash
python -m pytest im_test/tests/security/test_r3_im_unit.py im_test/tests/security/test_r3_identity_unit.py im_test/tests/security/test_r3_openapi_unit.py im_test/tests/security/test_r3_runner_unit.py -q
```

每个场景都用假服务模拟了「没修好」的各种情况，确认脚本会报失败，而不是误判通过。

## 给云主机 Cursor 的执行任务

1. 在 dm-test 仓库拉取并切到 `fix/im-security-r3-test`。保留现有未提交文件、`.env`、`.env.dev`、`.security/` 和历史报告；切分支会覆盖文件时先停下说明，不强制切换，不合并或推送 main。
2. 先跑上面的「本地单测」，确认全部通过。
3. 向用户确认 Jenkins 已经部署完成以及实际版本，填到 `IM_SECURITY_DEPLOYMENT`。没确认部署就不要往下跑。
4. 按「准备」一节补齐 `.security/im-r3.env`。IM 部分可以复用已有的专用账号和群配置，这次新增的只有 `IM_SECURITY_R3_CHANNEL_ID`；open-api 的两个账号由用户自己填。缺什么就列出来问用户，不自动登录、不建号、不拉群、不改成员关系，也不要在聊天或报告里贴出 token 和密码。
5. 按「运行」一节的顺序逐条执行，每条跑完先看结果再跑下一条。上一轮 `im` 已经全部通过的话，这次先跑 `identity`，再重跑一遍 `im` 确认没有弄坏。失败或结果不明时不要自动重跑，先按「结果怎么看」只读核对。
6. 不改脚本和断言来让用例通过，不改服务端配置，不清库，不操作生产。
7. 最后汇报：每条命令的通过、失败、跳过数量，每个失败或跳过的原话，报告目录，以及实际部署版本。跳过和没跑的单独列出，不写成通过。
