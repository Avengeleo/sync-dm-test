# 安全报告 r3（2026-12-24）dev 自测

验证 dm-im、open-api 两个仓库这一轮的修复在 dev 上是否生效。脚本在分支 `fix/im-security-r3-test`，不向 main 提交或推送。

- 要部署的代码：dm-im `develop@6b0a3f1`、open-api `develop@b2fec4b`，或之后包含它们的版本。**代码合进 develop 不等于已部署**，部署版本以 Jenkins 发布记录为准。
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
| openapi | `login_same_error` | 账号不存在和密码错误，返回的提示完全一样 |
| openapi | `login_lock` | 同一账号连错 10 次后，第 11 次被限制（用随机的不存在账号，不会锁真实账号） |
| openapi | `session_binding` | A 的登录态换成 B 的开发者 ID，或不带登录态，都被拒 |
| openapi | `app_read`、`app_write` | 读、改、删别人的小程序数据都被拒，别人的数据不变 |
| openapi | `bot_portal` | 后台看不到、改不了别人的机器人 |
| openapi | `bot_openapi` | 对外接口用自己的身份操作别人的机器人被拒 |
| openapi | `removed_routes` | `test1`、`test2` 两个测试接口已删除 |

im 共 15 项，openapi 共 8 项。另外要重跑旧套件 44、85、86，确认这轮改动没有弄坏上一轮的修复。

这些**不在脚本里**，报告里不能写成已通过：cash 回调的商户校验（这部分没进 develop）、日志脱敏、pprof、并发和内存类问题（只有 Go 单测）、影响业务待确认的那些项。

## 准备

配置放在 git 忽略的 `.security/im-r3.env`，一份文件供下面所有命令使用。已有 `.security/im-p2.env` 的话，前半部分可以直接复制过来。值里有 `#` 或空格时用单引号括起来。

```dotenv
IM_SECURITY_ENV=dev
IM_SECURITY_DEPLOYMENT=dm-im-6b0a3f1_open-api-b2fec4b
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

- **A（USER_ID）和 B（USER_ID2）**：两个专用测试账号，互为好友，token 有效。跑之前把两个账号的 App、PC、网页都正常退到离线。
- **普通群 `P2_GROUP_ID`**：A 是群主，`P2_GROUP_OWNER_UID` 就填 A 的 UID；B 是普通成员。
- **另一个普通群 `P2_OTHER_GROUP_ID`**：A、B 都在里面，只有旧套件 85 的跨群项用。不填则那一项受阻。
- **频道 `CHANNEL_ID`**：A 是成员，能发言、能 @所有人；**B 不是成员**。
- **`P2_MAX_FRAME_BYTES`、`P2_CMD_LIMIT_RATE`**：只有旧套件 86 用，照 dev 的 im-gateway 实际配置填 `maxFrameBytes`（没配时是 8388608）和 `cmdLimitRate`，不要猜。
- **`P2_CMD_LIMIT_CLOSE`**：对应 im-gateway 的 `cmdLimitClose`。现在默认不开，超限只记日志、不断开连接，填 0；dev 打开了才填 1。
- **open-api 两个账号**：属于不同开发者，状态正常，名下各至少有一个小程序。`OPEN_SECURITY_BASE_URL` 填 dev 开放平台服务的根地址，后台接口和对外接口是同一个服务。

## 运行

按顺序一条一条跑，每条都会生成新的报告目录：

```bash
python -m im_test.run_security_r3 --env-file .security/im-r3.env --suite im --allow-test-writes --fixtures-confirmed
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
- openapi：临时建 1 个小程序模块（未启用）和 3 个机器人，名字都以 `im-security-r3-` 开头，跑完自动删除。没删掉时报告会给出 ID，需要人工删。
- 正常情况下不会踢掉任何设备。如果 `kick_*` 失败，说明服务端还是旧逻辑，**A 或 B 的登录可能已经失效**，后面的用例会跟着受阻，要先确认部署再重新登录。

## 结果怎么看

| 现象 | 先查什么 |
| --- | --- |
| `group_own_cancel` 等报「对照消息没有出现」 | group-srv、group-job 是否都已部署，不是撤回的问题 |
| 刚发就撤回报业务码不符 | 单聊看 msg-srv、msg-job，群看 group-srv、group-job 是否是新版本 |
| `kick_*` 报「未明确拒绝」 | http-gateway 是否是新版本 |
| `channel_nonmember` 失败 | channel-srv、channel-pull-server、http-gateway 是否是新版本 |
| openapi 多数用例失败 | open-gateway 是否是新版本，地址是否填对 |
| `bot_openapi` 返回 10015 | 开发者账号状态不正常，换一个正常的账号 |
| 登录返回 5012 | 这个账号 15 分钟内错了太多次，等过了再跑 |

## 本地单测（不连环境）

```bash
python -m pytest im_test/tests/security/test_r3_im_unit.py im_test/tests/security/test_r3_openapi_unit.py im_test/tests/security/test_r3_runner_unit.py -q
```

每个场景都用假服务模拟了「没修好」的各种情况，确认脚本会报失败，而不是误判通过。

## 给云主机 Cursor 的执行任务

1. 在 dm-test 仓库拉取并切到 `fix/im-security-r3-test`。保留现有未提交文件、`.env`、`.env.dev`、`.security/` 和历史报告；切分支会覆盖文件时先停下说明，不强制切换，不合并或推送 main。
2. 先跑上面的「本地单测」，确认全部通过。
3. 向用户确认 Jenkins 已经部署完成以及实际版本，填到 `IM_SECURITY_DEPLOYMENT`。没确认部署就不要往下跑。
4. 按「准备」一节补齐 `.security/im-r3.env`。IM 部分可以复用已有的专用账号和群配置；open-api 的两个账号由用户自己填。缺什么就列出来问用户，不自动登录、不建号、不拉群、不改成员关系，也不要在聊天或报告里贴出 token 和密码。
5. 按「运行」一节的顺序逐条执行，每条跑完先看结果再跑下一条。失败或结果不明时不要自动重跑，先按「结果怎么看」只读核对。
6. 不改脚本和断言来让用例通过，不改服务端配置，不清库，不操作生产。
7. 最后汇报：每条命令的通过、失败、跳过数量，每个失败或跳过的原话，报告目录，以及实际部署版本。跳过和没跑的单独列出，不写成通过。
