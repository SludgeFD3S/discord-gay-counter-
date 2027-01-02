import os
import re
import asyncio
import sqlite3
import threading
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands, tasks
from discord import app_commands
from flask import Flask

# =========================
# 設定
# =========================

TOKEN = os.environ.get("DISCORD_TOKEN")
PORT = int(os.environ.get("PORT", 10000))

if not TOKEN:
    raise ValueError("DISCORD_TOKEN が設定されていません")

JST = ZoneInfo("Asia/Tokyo")




PATTERN = re.compile(
    r"ゲイ|げ[\s\S]*?い|ゲー|gay",
    re.IGNORECASE
)


# =========================
# データベース
# =========================

db = sqlite3.connect(
    "gay_count.db",
    check_same_thread=False
)

lock = threading.Lock()

with lock:
    db.execute("""
        CREATE TABLE IF NOT EXISTS counts (
            user_id TEXT PRIMARY KEY,
            username TEXT,
            count INTEGER DEFAULT 0
        )
    """)

    # 日別・月別履歴
    db.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            username TEXT,
            counted_at TEXT,
            amount INTEGER
        )
    """)

    db.commit()
    # 自動ランキングの投稿先設定
    db.execute("""
        CREATE TABLE IF NOT EXISTS bot_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    # 自動ランキングの投稿済み記録
    db.execute("""
        CREATE TABLE IF NOT EXISTS auto_ranking_posts (
            period_key TEXT PRIMARY KEY,
            posted_at TEXT
        )
    """)

# =========================
# カウント処理
# =========================

def add_count(user_id, username, amount):
    now = datetime.now(JST).isoformat()

    with lock:
        db.execute("""
            INSERT INTO counts (user_id, username, count)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                count = count + excluded.count
        """, (str(user_id), username, amount))

        db.execute("""
            INSERT INTO events
            (user_id, username, counted_at, amount)
            VALUES (?, ?, ?, ?)
        """, (str(user_id), username, now, amount))

        db.commit()


def get_count(user_id):
    with lock:
        result = db.execute(
            "SELECT count FROM counts WHERE user_id = ?",
            (str(user_id),)
        ).fetchone()

    return result[0] if result else 0


def get_ranking():
    with lock:
        return db.execute("""
            SELECT username, count
            FROM counts
            ORDER BY count DESC
            LIMIT 10
        """).fetchall()


def get_period_ranking(start, end):
    with lock:
        return db.execute("""
            SELECT user_id, username, SUM(amount) AS total
            FROM events
            WHERE counted_at >= ?
            AND counted_at < ?
            GROUP BY user_id
            ORDER BY total DESC
            LIMIT 10
        """, (start.isoformat(), end.isoformat())).fetchall()


def get_ranking_channel():
    with lock:
        result = db.execute("""
            SELECT value
            FROM bot_settings
            WHERE key = 'ranking_channel'
        """).fetchone()

    return int(result[0]) if result else None

    return int(result[0]) if result else None
    with lock:
        return db.execute("""
            SELECT username, count
            FROM counts
            ORDER BY count DESC
            LIMIT 10
        """).fetchall()


def get_period_count(user_id, period):
    now = datetime.now(JST)

    if period == "daily":
        start = now.strftime("%Y-%m-%d") + "T00:00:00"
        end = now.strftime("%Y-%m-%d") + "T23:59:59.999999"
    else:
        start = now.strftime("%Y-%m") + "-01T00:00:00"

        if now.month == 12:
            next_month = now.replace(
                year=now.year + 1, month=1, day=1
            )
        else:
            next_month = now.replace(
                month=now.month + 1, day=1
            )

        end = next_month.isoformat()

    with lock:
        result = db.execute("""
            SELECT COALESCE(SUM(amount), 0)
            FROM events
            WHERE user_id = ?
            AND counted_at >= ?
            AND counted_at < ?
        """, (
            str(user_id),
            start,
            end
        )).fetchone()

    return result[0]


# =========================
# Discord Bot
# =========================

intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)
# =========================
# 自動ランキング投稿先設定
# =========================

@bot.tree.command(
    name="setrankingchannel",
    description="このチャンネルを自動ランキングの投稿先に設定"
)
@app_commands.checks.has_permissions(administrator=True)
async def setrankingchannel(interaction: discord.Interaction):

    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message(
            "テキストチャンネルで実行してください。",
            ephemeral=True
        )
        return

    with lock:
        db.execute("""
            INSERT INTO bot_settings (key, value)
            VALUES ('ranking_channel', ?)
            ON CONFLICT(key)
            DO UPDATE SET value = excluded.value
        """, (str(interaction.channel.id),))

        db.commit()

    await interaction.response.send_message(
        f"✅ 自動ランキングの投稿先を {interaction.channel.mention} に設定しました！",
        ephemeral=True
    )
# =========================
# 自動ランキング投稿
# =========================

async def send_auto_ranking(period_key, title, start, end):

    channel_id = get_ranking_channel()

    if not channel_id:
        print("自動ランキング：投稿先が未設定です")
        return

    with lock:
        already_posted = db.execute("""
            SELECT 1 FROM auto_ranking_posts
            WHERE period_key = ?
        """, (period_key,)).fetchone()

    if already_posted:
        print(f"投稿済みのためスキップ：{period_key}")
        return

    channel = bot.get_channel(channel_id)

    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except discord.HTTPException as e:
            print(f"投稿先の取得に失敗：{e}")
            return

    ranking = get_period_ranking(start, end)

    if ranking:
        medals = ["🥇", "🥈", "🥉"]
        lines = []

        for i, (user_id, username, count) in enumerate(ranking):
            medal = medals[i] if i < 3 else f"{i + 1}位"

            lines.append(
                f"{medal} **{username}**：{count}回"
            )

        description = "\n".join(lines)
    else:
        description = "この期間の記録はありませんでした。"

    embed = discord.Embed(
        title=title,
        description=description,
        color=discord.Color.gold()
    )

    embed.set_footer(text="🌈 Discord Gay Counter")

    try:
        await channel.send(embed=embed)

        with lock:
            db.execute("""
                INSERT OR IGNORE INTO auto_ranking_posts
                (period_key, posted_at)
                VALUES (?, ?)
            """, (
                period_key,
                datetime.now(JST).isoformat()
            ))
            db.commit()

        print(f"自動ランキング投稿完了：{period_key}")

    except discord.HTTPException as e:
        print(f"自動ランキング投稿エラー：{e}")


@tasks.loop(time=dt_time(hour=0, minute=5, tzinfo=JST))
async def automatic_ranking():

    now = datetime.now(JST)

    # 毎月1日：前月のランキング
    if now.day == 1:

        if now.month == 1:
            previous_year = now.year - 1
            previous_month = 12
        else:
            previous_year = now.year
            previous_month = now.month - 1

        start = datetime(
            previous_year,
            previous_month,
            1,
            tzinfo=JST
        )

        if previous_month == 12:
            end = datetime(
                previous_year + 1,
                1,
                1,
                tzinfo=JST
            )
        else:
            end = datetime(
                previous_year,
                previous_month + 1,
                1,
                tzinfo=JST
            )

        await send_auto_ranking(
            f"monthly-{previous_year}-{previous_month:02d}",
            f"🏆 {previous_year}年{previous_month}月 月間ゲイランキング",
            start,
            end
        )

    # 1月1日：前年の年間ランキング
    if now.month == 1 and now.day == 1:

        previous_year = now.year - 1

        start = datetime(
            previous_year,
            1,
            1,
            tzinfo=JST
        )

        end = datetime(
            now.year,
            1,
            1,
            tzinfo=JST
        )

        await send_auto_ranking(
            f"yearly-{previous_year}",
            f"🏆 {previous_year}年 年間ゲイランキング",
            start,
            end
        )


@automatic_ranking.before_loop
async def before_automatic_ranking():
    await bot.wait_until_ready()

@bot.event
async def on_ready():
    print(f"Bot起動完了: {bot.user}")

    if not automatic_ranking.is_running():
        automatic_ranking.start()
        print("自動ランキング機能を起動しました")

    try:
        synced = await bot.tree.sync()
        print(f"コマンド同期完了: {len(synced)}個")
    except Exception as e:
        print(f"同期エラー: {e}")


# =========================
# メッセージ監視・通知
# =========================


@bot.event
async def on_message(message):

    if message.author.bot:
        return

    matches = PATTERN.findall(message.content)
    amount = len(matches)

    if amount > 0:

        # メンションした側をカウント
        add_count(
            message.author.id,
            message.author.display_name,
            amount
        )

        total = get_count(message.author.id)

        # 投稿者への通知
        await message.reply(
            f"🌈 **ゲイ🫵**\n"
            f"{message.author.display_name} さん +{amount}回！\n"
            f"現在の累計：**{total}回**",
            mention_author=False
        )

        # メンションされた側もカウント
        for member in message.mentions:

            if member.bot:
                continue

            add_count(
                member.id,
                member.display_name,
                amount
            )

            member_total = get_count(member.id)

            await message.channel.send(
                f"🌈 {member.mention} さんも +{amount}回！\n"
                f"現在の累計：**{member_total}回**"
            )

    await bot.process_commands(message)

# =========================
# 個人累計確認
# =========================

@bot.tree.command(
    name="gaycount",
    description="自分のゲイカウントを確認"
)
async def gaycount(interaction: discord.Interaction):

    count = get_count(interaction.user.id)

    embed = discord.Embed(
        title="🌈 ゲイカウント",
        description=f"{interaction.user.mention} の累計",
        color=discord.Color.purple()
    )

    embed.add_field(
        name="累計回数",
        value=f"**{count}回**",
        inline=False
    )

    await interaction.response.send_message(embed=embed)


# =========================
# ユーザー別ランキング
# =========================

@bot.tree.command(
    name="gayranking",
    description="ゲイランキングTOP10"
)
async def gayranking(interaction: discord.Interaction):

    ranking = get_ranking()

    if not ranking:
        await interaction.response.send_message(
            "まだ記録がありません！"
        )
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = []

    for i, (username, count) in enumerate(ranking):
        medal = medals[i] if i < 3 else f"{i + 1}位"

        lines.append(
            f"{medal} **{username}**：{count}回"
        )

    embed = discord.Embed(
        title="🏆 ゲイランキング",
        description="\n".join(lines),
        color=discord.Color.gold()
    )

    await interaction.response.send_message(embed=embed)


# =========================
# 日別カウント
# =========================

@bot.tree.command(
    name="gaydaily",
    description="今日のゲイカウントを確認"
)
async def gaydaily(interaction: discord.Interaction):

    count = get_period_count(
        interaction.user.id,
        "daily"
    )

    today = datetime.now(JST).strftime("%Y年%m月%d日")

    await interaction.response.send_message(
        f"📅 **{today} のゲイカウント**\n"
        f"{interaction.user.mention}：**{count}回**"
    )


# =========================
# 月別カウント
# =========================

@bot.tree.command(
    name="gaymonthly",
    description="今月のゲイカウントを確認"
)
async def gaymonthly(interaction: discord.Interaction):

    count = get_period_count(
        interaction.user.id,
        "monthly"
    )

    month = datetime.now(JST).strftime("%Y年%m月")

    await interaction.response.send_message(
        f"🗓️ **{month} のゲイカウント**\n"
        f"{interaction.user.mention}：**{count}回**"
    )


# =========================
# 管理者専用リセット
# =========================

@bot.tree.command(
    name="gayreset",
    description="指定ユーザーのカウントをリセット（管理者専用）"
)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(member="リセットするユーザー")
async def gayreset(
    interaction: discord.Interaction,
    member: discord.Member
):

    with lock:
        db.execute(
            "DELETE FROM counts WHERE user_id = ?",
            (str(member.id),)
        )

        db.execute(
            "DELETE FROM events WHERE user_id = ?",
            (str(member.id),)
        )

        db.commit()

    await interaction.response.send_message(
        f"♻️ {member.mention} のゲイカウントと履歴をリセットしました！"
    )


# =========================
# コマンド権限エラー
# =========================

@bot.tree.error
async def on_app_command_error(interaction, error):

    if isinstance(
        error,
        app_commands.MissingPermissions
    ):
        message = "⛔ このコマンドはサーバー管理者専用です。"

    else:
        print(f"コマンドエラー: {error}")
        message = "コマンドの実行中にエラーが発生しました。"

    if interaction.response.is_done():
        await interaction.followup.send(
            message,
            ephemeral=True
        )
    else:
        await interaction.response.send_message(
            message,
            ephemeral=True
        )


# =========================
# Render用HTTPサーバー
# =========================

app = Flask(__name__)


@app.route("/")
def home():
    return "Discord Gay Counter Bot is running!"


@app.route("/health")
def health():
    return {"status": "ok"}


def run_http():
    app.run(
        host="0.0.0.0",
        port=PORT
    )


# =========================
# 起動
# =========================

async def main():

    threading.Thread(
        target=run_http,
        daemon=True
    ).start()

    async with bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
