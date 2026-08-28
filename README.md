# Raw Archive

基于自建网关的的历史对话原文精确检索模块。

弥补长期记忆与近期记忆缺失的原文精确检索

## 为什么需要这个

当搭建一个有持久记忆的 AI 聊天应用（自建前端、自托管等）时，有两种不同的记忆需求：

| 需求 | 举例 | 解决方案 |
|------|------|----------|
| **背景上下文** | "我的偏好" | 长期记忆（向量库、近期摘要等） |
| **原文回溯** | "我当时到底怎么说的？" | **Raw Archive**（原文全文检索） |

这两者是互补的，不是互斥的。Raw Archive 主要用于解决第二个需求——精确的历史原文证据检索。

## 工作原理

```
用户消息到达
  │
  ▼
┌─────────────────────┐
│   trigger路由器         │  ← DS（小模型）判断：
│   (DS prompt)       │     none / raw_archive
└─────────┬───────────┘
          │ route = raw_archive
          ▼
┌─────────────────────┐
│   查询改写          │  ← DS 从自然语言中提取
│   (DS prompt)       │     适合全文检索的关键词
└─────────┬───────────┘
          │
          ▼
┌─────────────────────┐
│   SQLite FTS5       │  ← trigram 分词器，中英文
│   Trigram 全文搜索  │     混合文本都能处理
└─────────┬───────────┘
          │ top N 候选
          ▼
┌─────────────────────┐
│   中心上下文读取     │  ← 读取命中消息前后各 5 轮
│                     │     对话作为上下文
└─────────┬───────────┘
          │
          ▼
┌─────────────────────┐
│   上下文去噪摘要     │  ← DS 判断相关性，只保留
│   & 二次排序         │     和命中消息相关的上下文，
│   (DS prompt)       │     丢弃无关话题
└─────────┬───────────┘
          │ 保留的命中（score ≥ 阈值）
          ▼
┌─────────────────────┐
│   格式化 & 注入      │  ← 包装成 <raw_archive_context>
│                     │     插入用户消息
└─────────────────────┘
```

有**两个入口**：

1. **自动预注入** — trigger路由器在主模型看到消息之前决定触发 RA，检索到的上下文静默地插入到用户消息前面。
2. **模型主动工具调用** — 主模型在对话过程中意识到需要历史原文且trigger没有自动触发时，主动调用 `raw_archive_search` 工具。

## 文件结构

```
raw_archive/
├── config.py        # 配置 dataclass
├── pipeline.py      # 注入 pipeline + 工具搜索处理
├── prompts.py       # 两段 DS prompt（路由、查询改写、摘要）
└── storage.py       # SQLite 存储层（索引、搜索、上下文读取）

schema.sql           # SQLite 建表语句（索引 + FTS + debug）
config_example.yaml  # 配置示例
examples/
└── tool_definition.json   # 主模型的工具定义 schema
```

## 适配到你的系统

这是从生产系统中提取的**参考实现**，落地前需要根据自身情况调整。你需要适配以下几个部分：

### 1. 消息存储

存储层假设你的消息存在一张 SQLite 表里，有 `id`、`conversation_id`、`role`、`content`、`created_at` 这些字段。需要适配的方法：

- `get_message(message_id)` — 按 ID 取一条消息
- `get_centered_context(message_id, ...)` — 取命中消息前后的对话

如果你用 MongoDB、JSON 文件或其他格式，改写这两个方法就行。

### 2. 小模型客户端

Pipeline 需要一个 `slm` 对象，有两个 async 方法：

```python
await slm.raw_archive_build_query(user_text, router) → dict
await slm.raw_archive_summarize_context(
    user_text=..., search_intent=...,
    candidate=..., centered_context=...
) → dict
```

每个方法调用你的小模型（我用的是deepseek），用 `prompts.py` 里对应的 prompt，返回解析后的 JSON。

### 3. 注入点

在你的聊天处理逻辑里，当记忆路由器返回 `route=raw_archive` 时：

```python
from raw_archive.pipeline import build_injection

result = await build_injection(
    user_text=latest_user_message,
    slm=your_slm_client,
    storage=your_ra_storage,
    cfg=your_ra_config,
    router=router_response,
)

if result.injected:
    # 把 result.context_text 插入到用户消息的 content blocks 前面
    user_content_blocks.insert(0, {
        "type": "text",
        "text": result.context_text,
    })
```

### 4. 工具注册

把 `examples/tool_definition.json` 里的工具定义加到主模型的 tools 数组里。当模型调用时：

```python
from raw_archive.pipeline import execute_tool_search

result_text, trace = await execute_tool_search(
    arguments=tool_call_arguments,
    slm=your_slm_client,
    storage=your_ra_storage,
    cfg=your_ra_config,
)
# 把 result_text 作为 tool response 返回给模型
```

## 设计决策

**为什么用 FTS5 trigram 而不是向量搜索？**
对于原文检索，关键词/trigram 匹配比语义相似度更精确。用户问"我之前说了什么关于 X 的话"，要的是字面包含 X 的那条消息，不是语义上相似的消息。Trigram 还能原生处理中文，不需要额外的分词器。

**为什么用小模型做路由和摘要？**
记忆路由、查询改写、上下文去噪都是轻量的分类/提取任务。用便宜快速的小模型跑，延迟低，也不浪费主模型的上下文窗口。

**为什么要 centered context + 摘要，而不是只给命中消息？**
单独一条命中消息没有上下文往往没用（"对我同意"——同意什么？）。读取命中消息前后各 5 轮对话，然后让 DS 只总结相关的线索，能让主模型理解当时在聊什么，又不会把 11 轮原文全塞进去。

## 前端引用来源显示

当 RA 被触发并成功检索到历史原文时，可以在 AI 回复下方显示一个可折叠的引用来源卡片，让用户直接看到被引用的原话。

```
┌──────────────────────────────────────┐
│  [AI 的回复内容]                      │
│                                      │
│  ▶ 引用了 1 条历史对话                │  ← 点击展开
│  ┌────────────────────────────────┐  │
│  │ 👤 6/1 14:00                   │  │
│  │ 就是Cooper看女儿视频那段，     │  │
│  │ 我直接哭了...                  │  │
│  └────────────────────────────────┘  │
└──────────────────────────────────────┘
```

实现方式：后端在 RA 注入成功后，把命中原文的时间和内容通过 SSE 事件发给前端，前端在对应的 assistant 消息气泡里渲染引用卡片。

参考实现在 `examples/citation_card/` 目录下，包含 React 组件、CSS 样式和数据格式说明。

## 关于trigger路由器

这个 repo 里的trigger路由器（`prompts.py` 中的 `MEMORY_ROUTER_SYSTEM`）只负责判断：用户当前消息是否需要查原文。如果你的系统还有其他记忆通道（向量记忆库、摘要系统等），可以在路由器里加上对应的 route 选项，让它做多路分发。当前版本只保留了 `none`（不需要检索）和 `raw_archive`（需要查原文）两个路由。

## 技术栈

- **SQLite** + FTS5（trigram 分词器）— 不需要外部搜索服务
- **aiosqlite** — Python 异步 SQLite
- **任意小模型** — 用于路由和摘要（我们用 DeepSeek V4）
- **Python 3.10+**


## License

Source-available for noncommercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE).

Commercial use requires prior written permission from the copyright holder.
