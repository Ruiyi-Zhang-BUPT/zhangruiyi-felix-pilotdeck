# live smoke 的令牌处理与降级

本机 PilotDeck 服务的 `/api/skills/list` 需要 `Authorization: Bearer $PILOTDECK_TOKEN`。
令牌只从环境变量读取（由运行者从 `~/.pilotdeck/server-token` 注入），不出现在命令行参数、
源码、报告或证据文件；未设置令牌时 live-smoke 只做 `/health`，并写 `degraded: true`。

## 后果

- 证据只记录 HTTP 状态、计数与耗时；不记录请求头。
- 用户更换令牌无需改代码。
