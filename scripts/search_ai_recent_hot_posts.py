#!/usr/bin/env python3
import argparse
import json
import os
import sys
import textwrap
import urllib.parse
import urllib.request
from pathlib import Path


API_BASE = "https://api.x.com/2"

# 这是传给 X Recent Search API 的搜索语句。
# 它和你在 X 网页/客户端搜索框里输入关键词很像，但更偏“API 查询语法”：
# - OR 表示命中任意一个关键词即可，例如 AI 或 OpenAI 或 Claude。
# - 双引号表示精确短语，例如 "AI agent"。
# - lang:en 只要英文推文。
# - has:links 只要带链接的推文，更适合找资讯/文章/项目。
# - -is:retweet 排除转推。
# - -is:reply 排除回复，减少聊天噪音。
# - -is:nullcast 排除不正常展示在时间线里的广告/隐藏推文。
# 注意：API 返回的是 recent search 的结果，不等同于 X 网页里的“Top/Latest”
# 完整排序。脚本会先拿回一小批 recent 结果，再用互动指标自己排序。
DEFAULT_QUERY = (
    '(AI OR "artificial intelligence" OR "AI agent" OR "coding agent" '
    'OR LLM OR "large language model" OR OpenAI OR Anthropic OR Gemini '
    'OR Claude OR "Meta AI" OR xAI) lang:en has:links '
    "-is:retweet -is:reply -is:nullcast"
)
DEFAULT_TOKEN_FILE = Path("config/x-bearer-token.txt")


def read_bearer_token(token_file: Path) -> str:
    # Bearer Token 是访问 X API 的凭证。
    # 为了避免把密钥写进代码，脚本优先读取环境变量 X_BEARER_TOKEN；
    # 如果没设置，再读取本地 config/x-bearer-token.txt。
    env_token = os.environ.get("X_BEARER_TOKEN", "").strip()
    if env_token:
        return urllib.parse.unquote(env_token)

    if not token_file.exists():
        raise RuntimeError(
            "Bearer token not found. Set X_BEARER_TOKEN or create "
            f"{token_file}."
        )

    return urllib.parse.unquote(token_file.read_text(encoding="utf-8").strip())


def x_get(path: str, token: str, params: dict[str, str]) -> dict:
    # 把 params 编码到 URL query string 中，效果等价于 curl --get
    # 加多个 --data-urlencode 参数。urllib.parse.urlencode 会负责转义空格、
    # 引号、冒号等特殊字符，所以 DEFAULT_QUERY 可以直接传进来。
    url = f"{API_BASE}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url=url, method="GET")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error: {exc}") from exc


def calc_score(metrics: dict) -> int:
    # X API 只负责返回数据，不会告诉我们“热点分数”。
    # 这里自己定义一个简单分数：转推权重更高，收藏也计入。
    # 后面会按这个 score 排序，辅助挑出更像热点的内容。
    return (
        metrics.get("like_count", 0)
        + 2 * metrics.get("retweet_count", 0)
        + metrics.get("reply_count", 0)
        + metrics.get("quote_count", 0)
        + metrics.get("bookmark_count", 0)
    )


def extract_first_url(tweet: dict) -> str | None:
    # tweet.fields 里请求了 entities 后，推文里的链接会出现在
    # entities.urls。expanded_url 通常是 t.co 短链展开后的真实链接。
    urls = tweet.get("entities", {}).get("urls", [])
    if not urls:
        return None
    first = urls[0]
    return first.get("expanded_url") or first.get("url")


def normalize_posts(payload: dict) -> list[dict]:
    # 这里故意只整理 Post 本身，不展开作者信息。
    # 对“近期重点资讯”来说，正文、来源链接、发布时间和互动数据已经够做第一轮筛选；
    # 不请求 includes.users 可以避免额外返回 User resource，降低成本。
    posts = []
    for tweet in payload.get("data", []):
        metrics = tweet.get("public_metrics", {})
        post_id = tweet.get("id")
        posts.append(
            {
                "post_id": post_id,
                "created_at": tweet.get("created_at"),
                "text": tweet.get("text"),
                "source_url": extract_first_url(tweet),
                "x_url": (
                    f"https://x.com/i/web/status/{post_id}" if post_id else None
                ),
                "public_metrics": metrics,
                "score": calc_score(metrics),
            }
        )

    return posts


def fetch_recent_posts(
    token: str,
    query: str,
    max_results: int,
    pages: int,
) -> list[dict]:
    all_posts = []
    next_token = None

    for _ in range(pages):
        # 这里调用的是 X API v2 Recent Search：
        #   GET /2/tweets/search/recent
        #
        # 和你在 X 里直接搜的相同点：
        # - 都按 query 里的关键词、语言、是否带链接等条件过滤。
        #
        # 不同点：
        # - API 是结构化返回 JSON，适合程序处理。
        # - max_results 控制每次最多返回多少条，当前默认 10，省钱测试。
        # - tweet.fields 明确告诉 API 要返回哪些 Post 字段。
        # - 这里不传 expansions=author_id/user.fields，因为当前目标是资讯，
        #   不需要作者资料，少返回 User resource 可以省钱。
        # - API 的结果不一定完全等同网页端搜索排序，脚本会再自己排序。
        params = {
            "query": query,
            "max_results": str(max_results),
            "tweet.fields": "created_at,public_metrics,lang,entities",
        }
        if next_token:
            params["next_token"] = next_token

        payload = x_get("/tweets/search/recent", token, params)
        all_posts.extend(normalize_posts(payload))

        # 如果这一页后面还有更多结果，X 会在 meta.next_token 里给分页 token。
        # pages 控制最多翻几页；默认 pages=1，所以默认只发起 1 次 API 请求。
        next_token = payload.get("meta", {}).get("next_token")
        if not next_token:
            break

    return all_posts


def print_text(posts: list[dict]) -> None:
    for index, post in enumerate(posts, 1):
        metrics = post.get("public_metrics", {})
        print(f"{index}. score={post['score']}")
        print(f"   created_at: {post.get('created_at')}")
        print(
            "   metrics: "
            f"likes={metrics.get('like_count', 0)}, "
            f"retweets={metrics.get('retweet_count', 0)}, "
            f"replies={metrics.get('reply_count', 0)}, "
            f"quotes={metrics.get('quote_count', 0)}, "
            f"bookmarks={metrics.get('bookmark_count', 0)}, "
            f"impressions={metrics.get('impression_count', 0)}"
        )
        if post.get("source_url"):
            print(f"   source: {post['source_url']}")
        print(f"   x_post: {post.get('x_url')}")
        wrapped = textwrap.fill(
            post.get("text") or "",
            width=100,
            initial_indent="   text: ",
            subsequent_indent="         ",
        )
        print(wrapped)
        print()


def print_markdown(posts: list[dict]) -> None:
    print("| # | Score | Created At | Source | X Post | Text |")
    print("|---:|---:|---|---|---|---|")
    for index, post in enumerate(posts, 1):
        text = (post.get("text") or "").replace("\n", " ")
        text = text.replace("|", "\\|")
        if len(text) > 180:
            text = f"{text[:177]}..."
        source_url = post.get("source_url") or ""
        x_url = post.get("x_url") or ""
        created_at = post.get("created_at") or ""
        print(
            f"| {index} | {post['score']} | {created_at} | "
            f"{source_url} | {x_url} | {text} |"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Search recent English AI-related X posts and print hot posts. "
            "Default is low-cost test mode: fetch 10 posts and print top 5. "
            "For production top 10, use --max-results 100 --limit 10."
        )
    )
    parser.add_argument("--query", default=DEFAULT_QUERY, help="X recent search query.")
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="How many hot posts to print. Default: 5 for low-cost testing.",
    )
    parser.add_argument(
        "--max-results",
        type=int,
        default=10,
        help=(
            "Results per API page. X recent search supports 10-100. "
            "Default: 10 for low-cost testing."
        ),
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=1,
        help="How many API pages to fetch before ranking. Default: 1.",
    )
    parser.add_argument(
        "--token-file",
        type=Path,
        default=DEFAULT_TOKEN_FILE,
        help="Token file used when X_BEARER_TOKEN is not set.",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="Output format. Default: text.",
    )
    parser.add_argument(
        "--output",
        default="",
        help="Optional file path to write the selected posts as JSON.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if not 10 <= args.max_results <= 100:
        print("--max-results must be between 10 and 100.", file=sys.stderr)
        return 1
    if args.limit < 1:
        print("--limit must be positive.", file=sys.stderr)
        return 1
    if args.pages < 1:
        print("--pages must be positive.", file=sys.stderr)
        return 1

    try:
        token = read_bearer_token(args.token_file)
        posts = fetch_recent_posts(token, args.query, args.max_results, args.pages)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    # Recent Search 拿回来的是一批近期结果。为了找“热点”，这里按自定义
    # score 排序；如果 score 一样，再用 impression_count 做第二排序。
    posts.sort(
        key=lambda post: (
            post.get("score", 0),
            post.get("public_metrics", {}).get("impression_count", 0),
        ),
        reverse=True,
    )
    selected_posts = posts[: args.limit]

    if args.output:
        Path(args.output).write_text(
            json.dumps(selected_posts, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Wrote {len(selected_posts)} posts to {args.output}", file=sys.stderr)

    if args.format == "json":
        print(json.dumps(selected_posts, ensure_ascii=False, indent=2))
    elif args.format == "markdown":
        print_markdown(selected_posts)
    else:
        print_text(selected_posts)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
