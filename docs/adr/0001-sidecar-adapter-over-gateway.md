# 侧车适配层接 ACPs 合规网关，不改 PilotDeck 源码

PilotDeck 是已安装的本地工作台（`repos/PilotDeck` 只读参考），有自己的桌面端/服务端与 profile。
直接改源码或重启 App 会干扰用户当前工作。本项目用独立仓库 `zhangruiyi-felix-pilotdeck` 的
`pilotdeck_acps` 侧车：只读调用本机 HTTP API（`/health`、`/api/skills/list`）、登记 ACPs 能力、
走共享 `ACPsGateway`、导出证据。

## 后果

- 绕过侧车直连 3001 的路径不在门禁内。
- `HttpPilotDeck` 只接受 loopback 的 http `base_url`（`127.0.0.1` / `localhost` / `::1`），
  不跟随 HTTP 重定向、不走环境代理；令牌不会离开本机。
- 令牌仅从环境变量 `PILOTDECK_TOKEN` 读取（没有构造参数）；不写入任何文件或证据。
