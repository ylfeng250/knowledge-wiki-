# Nebula Gateway 架构设计文档

日期：2026-01-15
维护团队：基础架构平台组（Platform Core）

## 1. 核心服务与调用链

- **Nebula Gateway（`nebula-gateway`）** 是公司统一 API 入口网关，负责 TLS 终止、JWT 鉴权、限流与灰度路由。
- 下游主要依赖 **Auth Service（`auth-service`）** 进行 Token 校验，以及 **Billing Metering（`billing-metering`）** 上报调用计量事件（异步写入 Kafka Topic `metering.events.v2`）。
- 网关限流状态存放在 Redis 集群 `redis-ratelimit-prod`。

## 2. 关键接口

- `POST /v2/chat/completions`：统一推理代理接口，要求携带 `Authorization: Bearer <token>`，默认上游超时 `GATEWAY_UPSTREAM_TIMEOUT_MS=30000`（30 秒）。
- `GET /v2/healthz`：健康检查接口，免鉴权。

## 3. 限流与 SLA 指标

- 免费版租户默认限流：`RATE_LIMIT_FREE_RPM=60`（每分钟 60 次请求，按 API Key 维度统计）。
- 企业版租户默认限流：`RATE_LIMIT_ENT_RPM=3000`（每分钟 3000 次请求，按组织维度统计）。
- 网关核心可用性 SLA 目标：99.95%；P99 路由开销延迟 < 15ms。
- 触发限流时返回 HTTP 429 与业务错误码 `ERR_RATE_LIMIT_EXCEEDED`。
