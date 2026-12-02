# 客户接入与排障手册（运营维护版）

最后更新：2026-03-18
维护团队：开发者支持组（DevRel）

## 1. 常见限流说明

- 免费版默认每分钟 60 次请求（`RATE_LIMIT_FREE_RPM=60`）。
- 企业版默认限流为 **每分钟 5000 次请求（按全局租户池统计）**，如需更高配额请联系客户经理提工单。
- 触发限流会收到 `ERR_RATE_LIMIT_EXCEEDED`，建议客户端实现指数退避重试。

## 2. 鉴权失败排查

- 调用 `POST /v2/chat/completions` 若返回 `ERR_TOKEN_EXPIRED`（HTTP 401），说明 `auth-service` 校验 JWT 已过期。
- 网关支持旧版 `POST /v1/completions`，但该端点仅维持安全补丁，不再支持流式心跳保活。
