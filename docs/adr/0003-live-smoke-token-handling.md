# live smoke 的令牌处理、目标限制与降级

本机 PilotDeck 服务的 `/api/skills/list` 需要 `Authorization: Bearer $PILOTDECK_TOKEN`。
令牌只从环境变量读取（由运行者从 `~/.pilotdeck/server-token` 注入），不出现在命令行参数、
源码、报告或证据文件；`HttpPilotDeck` 没有令牌构造参数。未设置令牌时 live-smoke 只做
`/health`，并写 `degraded: true`。

`--base-url` / `HttpPilotDeck(base_url=...)` **只允许 loopback**：http 的 `127.0.0.1`、
`localhost` 或 `::1`（端口任意）；拒绝其他主机、非 http scheme、userinfo、query 与
fragment。请求使用不跟随重定向、不走环境代理的 opener：3xx 视为失败，`Authorization`
不会随重定向或代理离开本机。非法 `base_url` 在构造时抛 `ValueError`，消息不回显 URL
或凭据；CLI 捕获后以退出码 2 报错且不写输出文件。

## 后果

- live-smoke 报告记录：`at`、`base_url`（loopback）、`reachable`、`degraded`、`health`
  摘要（仅 `status`、`http_status`、`engine`；不保留 `pid`、`instanceId`、`timestamp`、
  `startedAt`、`installMode`）、`skills`（`http_status`、`count` 与最多 3 条仅含
  `slug/name/description/scope` 的样本）、`note`；失败时另有不含令牌的 `error`。
- 不记录请求头、令牌或响应原文；也不记录耗时。输出前仍对整份报告递归做令牌值脱敏。
- 用户更换令牌无需改代码。
