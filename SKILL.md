---
name: token-meter-manager
description: Token Meter 管理器 - 用于管理和监控多模型API使用的CLI工具。提供模型启用/禁用、添加/编辑/删除模型、切换调度模式和日志开关等功能。
---

# Token Meter 管理器

## 前置准备

### 默认配置

- **服务地址**: `http://127.0.0.1:9999`（请根据实际情况替换）
- **管理密码**: `admin-secure-password`（请替换为 config.json 中的 `admin_key`）

### 认证说明

所有管理 API 请求需要在 Header 中携带认证信息：

```
Authorization: Bearer <admin_key>
```

---

## API 端点列表

| 端点 | 方法 | 说明 |
|------|------|------|
| `/admin` | GET | 访问 Web 管理界面 |
| `/admin/status` | GET | 获取所有模型状态 |
| `/admin/models` | POST | 批量更新模型启用状态 |
| `/admin/model/{name}` | POST | 切换单个模型状态 |
| `/admin/model_config/{name}` | GET | 获取单个模型完整配置（含 API Key） |
| `/admin/add_model` | POST | 添加新模型 |
| `/admin/edit_model` | POST | 编辑现有模型 |
| `/admin/delete_model` | POST | 删除模型 |
| `/admin/mode` | POST | 切换调度模式 |
| `/admin/log` | POST | 切换交互日志开关 |

---

## 使用示例

### 1. 获取所有模型状态

```bash
curl http://127.0.0.1:9999/admin/status \
 -H "Authorization: Bearer admin-secure-password"
```

**响应示例：**

```json
{
 "mode": "round",
 "log_enabled": true,
 "models": [
 {
 "name": "Qwen3.5-27B",
 "platform": "魔塔",
 "model": "Qwen/Qwen3.5-27B",
 "enabled": true,
 "count": 100,
 "prompt_tokens": 5000,
 "completion_tokens": 10000,
 "total_tokens": 15000,
 "limit_count": 500,
 "limit_token": 0,
 "score": 80
 }
 ]
}
```

---

### 2. 批量更新模型启用状态

```bash
curl -X POST http://127.0.0.1:9999/admin/models \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '[
 {"name": "Qwen3.5-27B", "enabled": true},
 {"name": "Qwen3.5-122B-A10B", "enabled": false}
 ]'
```

**响应示例：**

```json
{
 "success": true
}
```

---

### 3. 切换单个模型状态

**启用模型：**

```bash
curl -X POST http://127.0.0.1:9999/admin/model/Qwen3.5-27B \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"enabled": true}'
```

**禁用模型：**

```bash
curl -X POST http://127.0.0.1:9999/admin/model/Qwen3.5-27B \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"enabled": false}'
```

---

### 4. 获取单个模型完整配置（含 API Key）

```bash
curl http://127.0.0.1:9999/admin/model_config/Qwen3.5-27B \
 -H "Authorization: Bearer admin-secure-password"
```

**响应示例：**

```json
{
 "success": true,
 "model": {
 "name": "Qwen3.5-27B",
 "platform": "魔塔",
 "url": "https://api-inference.modelscope.cn/v1",
 "key": "ms-ec1dbfdc-8dd1-4809-a248-843c7fe55edb",
 "model": "Qwen/Qwen3.5-27B",
 "score": 80,
 "limit_count": 500,
 "limit_token": 0,
 "limit_trigger": "",
 "switchon": true
 }
}
```

---

### 5. 添加新模型

```bash
curl -X POST http://127.0.0.1:9999/admin/add_model \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{
 "name": "New-Model",
 "platform": "OpenRouter",
 "url": "https://openrouter.ai/api/v1",
 "key": "sk-or-v1-xxxxxxxxxx",
 "model": "meta-llama/llama-3-70b-instruct",
 "score": 85,
 "limit_count": 100,
 "limit_token": 0,
 "limit_trigger": "",
 "switchon": true
 }'
```

**必填字段：** `name`, `url`, `key`, `model`
**可选字段：** `platform`, `score`, `limit_count`, `limit_token`, `limit_trigger`, `switchon`

---

### 6. 编辑现有模型

```bash
curl -X POST http://127.0.0.1:9999/admin/edit_model \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{
 "original_name": "Qwen3.5-27B",
 "name": "Qwen3.5-27B-Updated",
 "platform": "魔塔",
 "url": "https://api-inference.modelscope.cn/v1",
 "key": "ms-new-key-xxxxxxxxxx",
 "model": "Qwen/Qwen3.5-27B",
 "score": 90,
 "limit_count": 600,
 "limit_token": 0,
 "limit_trigger": "",
 "switchon": true
 }'
```

> **注意**：如果 `key` 字段为空或以 `*` 开头，将保留原始 API Key 不变。

---

### 7. 删除模型

```bash
curl -X POST http://127.0.0.1:9999/admin/delete_model \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"name": "Qwen3.5-27B"}'
```

---

### 8. 切换调度模式

**轮流模式：**

```bash
curl -X POST http://127.0.0.1:9999/admin/mode \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"mode": "round"}'
```

**专一模式：**

```bash
curl -X POST http://127.0.0.1:9999/admin/mode \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"mode": "priority"}'
```

**高分轮流 A（前 2 名轮流）：**

```bash
curl -X POST http://127.0.0.1:9999/admin/mode \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"mode": "top2_round"}'
```

**高分轮流 B（前 3 名轮流）：**

```bash
curl -X POST http://127.0.0.1:9999/admin/mode \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"mode": "top3_round"}'
```

**响应示例：**

```json
{
 "success": true,
 "mode": "round"
}
```

---

### 9. 切换交互日志开关

**启用日志：**

```bash
curl -X POST http://127.0.0.1:9999/admin/log \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"log_enabled": true}'
```

**禁用日志：**

```bash
curl -X POST http://127.0.0.1:9999/admin/log \
 -H "Authorization: Bearer admin-secure-password" \
 -H "Content-Type: application/json" \
 -d '{"log_enabled": false}'
```

---

## 调度模式说明

| 模式 | 值 | 说明 |
|------|-----|------|
| 轮流模式 | `round` | 所有启用的模型按顺序轮流使用，均匀分配请求 |
| 专一模式 | `priority` | 始终使用权重（score）最高的启用模型 |
| 高分轮流 A | `top2_round` | 分数最高的 2 个可用模型轮流调用 |
| 高分轮流 B | `top3_round` | 分数最高的 3 个可用模型轮流调用 |

---

## 错误响应

**认证失败（401）：**

```json
{
 "error": "Unauthorized",
 "reason": "missing"
}
```

```json
{
 "error": "Unauthorized",
 "reason": "invalid"
}
```

**请求方法错误（405）：**

```json
{
 "error": "Method Not Allowed"
}
```

**模型不存在（404）：**

```json
{
 "error": "Model 'xxx' not found"
}
```

---

## 提示

1. **Windows PowerShell** 用户使用反引号 `` ` `` 代替反斜杠 `\` 作为续行符
2. 请将示例中的 IP 地址和密码替换为你的实际配置
3. 所有管理 API 都需要 `admin_key` 认证，与 API 调用的 `auth_keys` 不同