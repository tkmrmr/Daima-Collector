import os
import sqlite3

import tweepy
from discordwebhook import Discord

from idols import IDOLS

QUERY_TWEET = "(#シンデレラガール総選挙2026 OR #シンデレラガールズ総選挙) 募集 (ダイマ OR 投票先) -is:reply -is:retweet"
REPLY_FILTER = "(((検索 OR FF外 OR TL) 失礼) OR (はじめまして OR 初めまして) OR ダイマ) -交換 -譲渡 -お譲り -買取 -フォロー -仲良く -ありがとう is:reply -is:retweet"


def build_reply_queries(max_length: int = 480) -> list[str]:
    """アイドル名を指定文字数以内の検索クエリに分割する"""
    queries: list[str] = []
    terms: list[str] = []

    for idol in IDOLS:
        term = f'"{idol}"'
        candidate_terms = [*terms, term]
        candidate = f"({' OR '.join(candidate_terms)}) {REPLY_FILTER}"

        if len(candidate) > max_length:
            if not terms:
                raise ValueError(f"検索語が長すぎます: {idol}")
            queries.append(f"({' OR '.join(terms)}) {REPLY_FILTER}")
            terms = [term]
        else:
            terms = candidate_terms

    if terms:
        queries.append(f"({' OR '.join(terms)}) {REPLY_FILTER}")

    return queries


QUERY_REPLIES = build_reply_queries()


# API情報
bearer_token = os.environ["TWITTER_BEARER_TOKEN"]

# DiscordのWebhook URL
discord = Discord(url=os.environ["DISCORD_WEBHOOK_URL"])


def get_last_tweet_id(query_name: str) -> int | None:
    conn = sqlite3.connect("tweet.db")
    cursor = conn.cursor()
    cursor.execute(
        "SELECT last_tweet_id FROM last_tweets WHERE query_name = ?", (query_name,)
    )
    result = cursor.fetchone()
    conn.close()
    if result:
        return int(result[0])
    else:
        return None


def update_last_tweet_id(query_name: str, last_tweet_id: str | int) -> None:
    conn = sqlite3.connect("tweet.db")
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO last_tweets (query_name, last_tweet_id, updated_at) 
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(query_name) DO UPDATE SET
            last_tweet_id = excluded.last_tweet_id,
            updated_at = CURRENT_TIMESTAMP;
        """,
        (query_name, str(last_tweet_id)),
    )
    conn.commit()
    conn.close()


def post_to_discord(tweet_url: str) -> None:
    response = discord.post(content=tweet_url)
    response.raise_for_status()  # 失敗時にDBが更新されないようにする


def get_origin_tweet_ids(
    client: tweepy.Client, reply_candidates: list[tweepy.Tweet]
) -> list[int]:
    """返信と起点の投稿者が同じユーザの場合を除外して起点のツイートIDを返す"""
    if not reply_candidates:
        return []

    response_origins = client.get_tweets(
        ids=list({r.conversation_id for r in reply_candidates}),
        tweet_fields=["author_id"],
    )
    origin_author_ids = {
        tweet.id: tweet.author_id for tweet in response_origins.data or []
    }
    return [
        r.conversation_id
        for r in reply_candidates
        if origin_author_ids.get(r.conversation_id) != r.author_id
    ]


def get_newest_tweet_id(response: tweepy.Response) -> int | None:
    raw_newest_id = response.meta.get("newest_id")
    return int(raw_newest_id) if raw_newest_id is not None else None


def main() -> None:
    client = tweepy.Client(bearer_token=bearer_token)

    last_reply_id = get_last_tweet_id("reply")
    last_tweet_id = get_last_tweet_id("tweet")

    new_call_tweet_ids: list[int] = []
    newest_reply_id: int | None = None

    for query in QUERY_REPLIES:
        response_reply = client.search_recent_tweets(
            query=query,
            since_id=last_reply_id,
            max_results=10,
            tweet_fields=[
                "created_at",
                "author_id",
                "referenced_tweets",
                "conversation_id",
            ],
        )
        reply_candidates = [
            r
            for r in response_reply.data or []
            if last_tweet_id is None or r.conversation_id > last_tweet_id
        ]
        new_call_tweet_ids.extend(get_origin_tweet_ids(client, reply_candidates))

        response_newest_reply_id = get_newest_tweet_id(response_reply)
        if response_newest_reply_id is not None:
            newest_reply_id = max(
                newest_reply_id or response_newest_reply_id,
                response_newest_reply_id,
            )

    response_tweet = client.search_recent_tweets(
        query=QUERY_TWEET,
        since_id=last_tweet_id,
        max_results=10,
        tweet_fields=[
            "created_at",
            "author_id",
            "referenced_tweets",
            "conversation_id",
        ],
    )
    for t in response_tweet.data or []:
        if t and t.id not in new_call_tweet_ids:
            new_call_tweet_ids.append(t.id)

    newest_tweet_id = get_newest_tweet_id(response_tweet)

    # 新しいツイートがあればDiscordにリンクを投稿
    if new_call_tweet_ids:
        for tweet_id in list(dict.fromkeys(new_call_tweet_ids)):
            post_to_discord(f"https://x.com/i/web/status/{tweet_id}")

    # DBの更新
    if newest_reply_id is not None and (
        last_reply_id is None or newest_reply_id > last_reply_id
    ):
        update_last_tweet_id("reply", newest_reply_id)
    if newest_tweet_id is not None and (
        last_tweet_id is None or newest_tweet_id > last_tweet_id
    ):
        update_last_tweet_id("tweet", newest_tweet_id)


if __name__ == "__main__":
    main()
