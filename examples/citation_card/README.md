# 引用来源卡片（Citation Card）

当 Raw Archive 被触发并成功检索到历史原文时，可以在 AI 回复下方显示一个可折叠的引用来源卡片，让用户看到被引用的原话和时间。

## 效果

```
┌──────────────────────────────────────┐
│  [AI 的回复内容]                      │
│                                      │
│  ▶ 引用了 1 条历史对话                │  ← 折叠状态
└──────────────────────────────────────┘

┌──────────────────────────────────────┐
│  [AI 的回复内容]                      │
│                                      │
│  ▼ 引用了 1 条历史对话                │  ← 展开状态
│  ┌────────────────────────────────┐  │
│  │ 👤 6/1 14:00                   │  │
│  │ 就是Cooper看女儿视频那段，     │  │
│  │ 我直接哭了...                  │  │
│  └────────────────────────────────┘  │
└──────────────────────────────────────┘
```

## 数据来源

在后端的 SSE `done` 事件中添加 `ra_sources` 字段：

```json
{
  "event": "done",
  "assistant_message_id": "msg_xxx",
  "ra_sources": [
    {
      "time": "2026-06-01T14:00:00.000Z",
      "role": "user",
      "text": "就是Cooper看女儿视频那段，我直接哭了，感觉时间的重量压在胸口上"
    }
  ]
}
```

### 后端构建逻辑

RA 注入成功后，从 trace 的 kept items 中读取原始消息：

```python
ra_sources = []
if raw_archive_result.injected:
    for item in (raw_archive_result.trace.get("kept") or []):
        mid = item.get("message_id")
        if not mid:
            continue
        orig = await storage.get_message(mid)
        if orig:
            text = extract_plain_text(orig.get("content"))
            ra_sources.append({
                "time": orig.get("created_at") or item.get("timestamp", ""),
                "role": orig.get("role", ""),
                "text": text[:500],
            })
```

然后把 `ra_sources` 加到 SSE `done` 事件的 payload 里。

## 前端参考实现（React）

见 `RaSourcesCard.tsx` — 一个最简的 React 组件，可折叠显示引用来源。

前端需要在 SSE 消费时捕获 `ra_sources`，按 `assistant_message_id` 存起来，然后在对应的 assistant 消息气泡里渲染。

### 数据流

```
SSE done event (ra_sources)
  → 前端 state: Map<assistant_id, RaSource[]>
    → 传给消息列表组件
      → assistant 气泡里渲染 RaSourcesCard
```
