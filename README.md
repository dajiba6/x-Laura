# X API 英文 AI 资讯抓取说明

## 给业务同学的简短说明

这个脚本可以理解成一个“自动去 X 上搜英文 AI 资讯的小工具”。它会按我们设定好的关键词，比如 OpenAI、Claude、AI agent、LLM 等，在 X 最近的公开内容里找带链接的英文 Posts，然后按点赞、转发、回复、收藏等互动数据做一个简单排序，挑出更可能值得关注的几条内容。

它不是在做完整的新闻爬虫，也不是直接复刻 X 网页里的热门榜。更准确地说，它是一个低成本线索筛选器：先用 X API 找到近期可能有价值的 AI 资讯链接，再把结果保存成 JSON，后续可以交给人看，也可以交给 LLM 做中文摘要、去重和日报整理。

这个项目当前用 `scripts/search_ai_recent_hot_posts.py` 抓取近期英文 AI 相关资讯。目标不是做账号分析，而是低成本找到带来源链接的近期重点内容，后续再给 LLM 做摘要、翻译或日报。

## 当前脚本调用的 API

脚本调用的是 X API v2 Recent Search：

```text
GET /2/tweets/search/recent
```

它会在最近一段时间内搜索匹配 `query` 的 Posts，并返回 JSON。这个流程类似你在 X 搜索框里输入关键词，但有几个重要区别：

- API 返回结构化数据，适合程序排序、过滤和保存。
- API 的结果不等同于网页端的 `Top` 或 `Latest` 排序。
- 脚本会先拿到一批 recent results，再用本地 `score` 排出相对热门的资讯。
- 默认只请求 1 页、10 条结果，属于低成本测试模式。

## Query 怎么写

当前默认 query 大致是：

```text
(AI OR "artificial intelligence" OR "AI agent" OR "coding agent" OR LLM OR "large language model" OR OpenAI OR Anthropic OR Gemini OR Claude OR "Meta AI" OR xAI) lang:en has:links -is:retweet -is:reply -is:nullcast
```

常用 operator：

- `OR`：命中任意一个关键词即可，比如 `OpenAI OR Anthropic OR Claude`。
- `"AI agent"`：双引号表示精确短语。
- `lang:en`：只要英文内容。
- `has:links`：只要带链接的内容，更适合抓资讯、文章、项目。
- `-is:retweet`：排除转推。
- `-is:reply`：排除回复，减少聊天噪音。
- `-is:nullcast`：排除不正常展示在时间线里的隐藏/广告类内容。
- `from:OpenAI`：只搜索指定账号发的内容。
- `url:techcrunch.com`：只搜索链接里包含指定域名的内容。

示例：只搜几个官方账号发的英文带链接内容：

```bash
uv run python scripts/search_ai_recent_hot_posts.py \
  --query '(from:OpenAI OR from:AnthropicAI OR from:GoogleDeepMind OR from:xai) lang:en has:links -is:retweet -is:reply'
```

示例：只搜重点媒体来源：

```bash
uv run python scripts/search_ai_recent_hot_posts.py \
  --query '(url:techcrunch.com OR url:theverge.com OR url:reuters.com) (AI OR OpenAI OR Anthropic OR Nvidia) lang:en -is:retweet'
```

## 为什么不请求作者信息

X API 可以在 Search 时通过这些参数同时返回作者信息：

```text
expansions=author_id
user.fields=username,name,verified,public_metrics
```

但当前目标是“近期重点资讯”，不需要作者画像、粉丝数或认证状态。为了省钱，脚本只请求 Post 字段：

```text
tweet.fields=created_at,public_metrics,lang,entities
```

这样输出只保留资讯相关字段：

- `post_id`
- `created_at`
- `text`
- `source_url`
- `x_url`
- `public_metrics`
- `score`

其中 `x_url` 使用 `https://x.com/i/web/status/{post_id}`，不依赖用户名。

## 参数含义

- `--max-results`：每次 API 请求最多返回多少条。X Recent Search 常用范围是 `10-100`，脚本默认 `10`。
- `--pages`：最多翻几页。默认 `1`，所以默认只发起 1 次 API 请求。
- `--limit`：本地排序后输出多少条。默认 `5`。
- `--output`：把选出的结果保存成 JSON 文件。
- `--format`：终端输出格式，支持 `text`、`json`、`markdown`。

注意：`max-results` 是“向 X API 拉多少条”，`limit` 是“本地最后保留多少条”。想省钱，优先控制 `max-results` 和 `pages`。

## 运行命令

低成本测试，拉 10 条，输出前 5 条：

```bash
uv run python scripts/search_ai_recent_hot_posts.py \
  --output data/ai_news_test.json
```

正式拉取 10 条资讯，扩大候选池到 100 条：

```bash
uv run python scripts/search_ai_recent_hot_posts.py \
  --max-results 100 \
  --limit 10 \
  --output data/ai_news_top10.json
```

输出 Markdown 方便快速阅读：

```bash
uv run python scripts/search_ai_recent_hot_posts.py \
  --format markdown
```

## 热度排序怎么做

X API 返回的是 recent search 结果，不直接给“资讯重要性”。脚本本地计算一个启发式分数：

```text
score = like_count + 2 * retweet_count + reply_count + quote_count + bookmark_count
```

排序时先看 `score`，如果分数相同，再看 `impression_count`。

这个排序适合低成本筛选，不等同于 X 官方网页端 `Top` 排序，也不保证一定是最重要新闻。后续如果要做日报，建议把 JSON 结果再交给 LLM 做去重、过滤推广内容、中文摘要和重要性判断。

## 成本控制建议

- 开发测试时保持默认参数：`--max-results 10 --pages 1 --limit 5`。
- 需要更高质量时，先试 `--max-results 50 --limit 10`，再考虑 `100`。
- 不要默认加作者展开字段，除非确实需要账号信息。
- 如果要覆盖多个方向，优先拆成少量精准 query，而不是一个很宽的 query 扫大量结果。
- 在 X Developer Console 里设置 spending limit，避免测试时超预算。
