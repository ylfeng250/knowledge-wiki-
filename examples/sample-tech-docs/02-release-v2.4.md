# Nebula Gateway v2.4 发布说明与变更记录

发布日期：2026-03-10
版本：`v2.4.0`

## 1. 重大配置变更（破坏性/弃用）

- 旧配置项 `GATEWAY_UPSTREAM_TIMEOUT_MS`（原默认 30000ms）已于 2026-03-10 **正式弃用（Deprecated）**，并将在 `v3.0.0` 移除。
- 新配置项 `UPSTREAM_READ_TIMEOUT_MS` 取代旧配置，默认值调整为 `60000`（60 秒），以适配长思考推理请求。
- 新增配置开关 `ENABLE_STREAM_KEEPALIVE=true`，避免长连接被上游负载均衡在 45 秒处断开。

## 2. 限流与配额调整

- 根据 2026 Q1 成本评估，产品团队决定将企业版默认限流调整为 **每分钟 2000 次请求（按租户维度）**，但运营手册尚未同步更新。
- 新增错误码 `ERR_UPSTREAM_STREAM_ABORTED`（HTTP 502），用于标识流式输出中途被上游切断的场景。

## 3. 遗留问题

- `billing-metering` 在高并发下切换到 `metering.events.v3` 的时间表尚未最终敲定，需与计费团队确认。
