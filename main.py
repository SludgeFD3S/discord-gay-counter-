
import discord
from discord import app_commands
from discord.ext import commands
from flask import Flask
from threading import Thread
from datetime import datetime, timedelta, timezone
import sqlite3
import re
import os
import asyncio

# =========================
# 基本設定
# =========================

TOKEN = os.getenv("DISCORD_TOKEN")
DB_NAME = "gay_count.db"

JST = timezone(timedelta(hours=9))

PATTERN = re.compile(r"ゲイ|げい|gay", re.IGNORECASE)

intents = discord.Intents.default()
intents.message_content = True
intents.messages = True

bot = commands.Bot(command_prefix="!", intents=intents)

# =========================
# Flask（Render用）
# =========================

app = Flask(__name__)

@app.route("/")
def home():
    return "Bot is running!"

@app.route("/health")
def health():
    return "OK", 200

def run_flask():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

# =========================
# データベース
# =========================

def connect_db():
    return sqlite3.connect(DB_NAME)

def initialize_db():
    with connect_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS counts (
                user_id TEXT PRIMARY KEY,
                username TEXT,
                count INTEGER DEFAULT 0
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT,
                username TEXT,
                counted_at TEXT,
                amount INTEGER
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS processed_messages (
                message_id TEXT PRIMARY KEY
            )
        """)

initialize_db()

# =========================
# カウント処理
# =========================

def count_message(message, notify=True):
    amount = len(PATTERN.findall(message.content))

    if amount == 0:
        return False

    if message.author.bot:
        return False

    # 投稿者とメンションされた人を対象にする
    users = {message.author.id: message.author}

    for member in message.mentions:
        if not member.bot:
            users[member.id] = member

    now = datetime.now(JST).isoformat()

    with connect_db() as conn:
        # 同じメッセージの二重カウントを防止
        cursor = conn.execute(
            "INSERT OR IGNORE INTO processed_messages (message_id) VALUES (?)",
            (str(message.id),)
        )

        if cursor.rowcount == 0:
            return False

        for user_id, user in users.items():
            uid = str(user_id)
            username = user.display_name

            conn.execute("""
                INSERT INTO counts (user_id, username, count)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id)
                DO UPDATE SET
                    username = excluded.username,
                    count = count + excluded.count
            """, (uid, username, amount))

            conn.execute("""
                INSERT INTO events
                (user_id, username, counted_at, amount)
                VALUES (?, ?, ?, ?)
            """, (uid, username, now, amount))

    if notify:
        names = ", ".join(
            f"{user.display_name}" for user in users.values()
        )

        async def send_notice():
            try:
                await message.reply(
                    f"🌈 {names} にそれぞれ {amount} ゲイカウント！",
                    mention_author=False
                )
            except discord.HTTPException:
                pass

        asyncio.create_task(send_notice())

    return True

# =========================
# メッセージ監視
# =========================

@bot.event
async def on_message(message):
    if message.author.bot:
        return

    count_message(message)

    await bot.process_commands(message)

# =========================
# 累計カウント
# =========================

@bot.tree.command(name="gaycount", description="自分または指定ユーザーの累計カウント")
@app_commands.describe(user="確認したいユーザー")
async def gaycount(
    interaction: discord.Interaction,
    user: discord.Member = None
):
    target = user or interaction.user

    with connect_db() as conn:
        row = conn.execute(
            "SELECT count FROM counts WHERE user_id = ?",
            (str(target.id),)
        ).fetchone()

    total = row[0] if row else 0

    await interaction.response.send_message(
        f"🌈 {target.display_name} の累計ゲイカウント：**{total}回**"
    )

# =========================
# ランキング
# =========================

@bot.tree.command(name="gayranking", description="ゲイカウントランキング")
async def gayranking(interaction: discord.Interaction):
    with connect_db() as conn:
        rows = conn.execute("""
            SELECT username, count
            FROM counts
            ORDER BY count DESC
            LIMIT 10
        """).fetchall()

    if not rows:
        await interaction.response.send_message("まだ記録がありません。")
        return

    result = "\n".join(
        f"**{i + 1}位** {name}：{count}回"
        for i, (name, count) in enumerate(rows)
    )

    await interaction.response.send_message(
        f"🏆 **ゲイカウントランキング**\n{result}"
    )

# =========================
# 今日のカウント
# =========================

@bot.tree.command(name="gaydaily", description="今日のゲイカウント")
async def gaydaily(interaction: discord.Interaction):
    today = datetime.now(JST).strftime("%Y-%m-%d")

    with connect_db() as conn:
        rows = conn.execute("""
            SELECT username, SUM(amount)
            FROM events
            WHERE substr(counted_at, 1, 10) = ?
            GROUP BY user_id
            ORDER BY SUM(amount) DESC
            LIMIT 10
        """, (today,)).fetchall()

    if not rows:
        await interaction.response.send_message("今日はまだ記録がありません。")
        return

    result = "\n".join(
        f"**{i + 1}位** {name}：{count}回"
        for i, (name, count) in enumerate(rows)
    )

    await interaction.response.send_message(
        f"📅 **今日のランキング**\n{result}"
    )

# =========================
# 今月のカウント
# =========================

@bot.tree.command(name="gaymonthly", description="今月のゲイカウント")
async def gaymonthly(interaction: discord.Interaction):
    month = datetime.now(JST).strftime("%Y-%m")

    with connect_db() as conn:
        rows = conn.execute("""
            SELECT username, SUM(amount)
            FROM events
            WHERE substr(counted_at, 1, 7) = ?
            GROUP BY user_id
            ORDER BY SUM(amount) DESC
            LIMIT 10
        """, (month,)).fetchall()

    if not rows:
        await interaction.response.send_message("今月はまだ記録がありません。")
        return

    result = "\n".join(
        f"**{i + 1}位** {name}：{count}回"
        for i, (name, count) in enumerate(rows)
    )

    await interaction.response.send_message(
        f"🗓️ **今月のランキング**\n{result}"
    )

# =========================
# 管理者専用：全データリセット
# =========================

@bot.tree.command(name="gayreset", description="全ゲイカウントをリセット（管理者専用）")
@app_commands.checks.has_permissions(administrator=True)
async def gayreset(interaction: discord.Interaction):
    with connect_db() as conn:
        conn.execute("DELETE FROM counts")
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM processed_messages")

    await interaction.response.send_message(
        "🗑️ 全ゲイカウントをリセットしました。"
    )

# =========================
# 管理者専用：過去30日間の再集計
# =========================

backfill_running = False

@bot.tree.command(
    name="gaybackfill",
    description="このチャンネルの過去30日間を再集計（管理者専用）"
)
@app_commands.checks.has_permissions(administrator=True)
async def gaybackfill(interaction: discord.Interaction):
    global backfill_running

    if backfill_running:
        await interaction.response.send_message(
            "現在、別の過去ログ集計が実行中です。",
            ephemeral=True
        )
        return

    channel = interaction.channel
    guild = interaction.guild

    if guild is None or not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message(
            "サーバー内のテキストチャンネルで実行してください。",
            ephemeral=True
        )
        return

    permissions = channel.permissions_for(guild.me)

    if not permissions.view_channel or not permissions.read_message_history:
        await interaction.response.send_message(
            "このチャンネルの閲覧権限とメッセージ履歴を読む権限が必要です。",
            ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)

    backfill_running = True

    try:
        # 過去30日間
        cutoff = datetime.now(JST) - timedelta(days=30)

        # 既存データを全消去して再構築
        with connect_db() as conn:
            conn.execute("DELETE FROM counts")
            conn.execute("DELETE FROM events")
            conn.execute("DELETE FROM processed_messages")

        scanned = 0
        counted = 0

        async for message in channel.history(
            limit=None,
            after=cutoff,
            oldest_first=True
        ):
            scanned += 1

            if count_message(message, notify=False):
                counted += 1

        await interaction.followup.send(
            f"✅ 過去ログの再集計が完了しました！\n"
            f"対象チャンネル：{channel.mention}\n"
            f"集計期間：過去30日間\n"
            f"確認メッセージ数：{scanned}件\n"
            f"カウント対象メッセージ数：{counted}件\n"
            f"既存の累計はリセットされ、新しい集計結果に置き換わりました。"
        )

    except discord.Forbidden:
        await interaction.followup.send(
            "❌ メッセージ履歴を読み取る権限がありませんでした。"
        )

    except Exception as error:
        print(f"Backfill error: {error}")
        await interaction.followup.send(
            "❌ 集計中にエラーが発生しました。Renderのログを確認してください。"
        )

    finally:
        backfill_running = False

# =========================
# 起動
# =========================

@bot.event
async def on_ready():
    print(f"ログインしました：{bot.user}")

    try:
        await bot.tree.sync()
        print("スラッシュコマンドを同期しました。")
    except Exception as error:
        print(f"コマンド同期エラー：{error}")

async def main():
    if not TOKEN:
        raise RuntimeError("DISCORD_TOKEN が設定されていません。")

    await bot.start(TOKEN)

if __name__ == "__main__":
    Thread(target=run_flask, daemon=True).start()
    asyncio.run(main())
