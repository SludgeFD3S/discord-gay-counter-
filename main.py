
import os
import re
import asyncio
import sqlite3
import threading

import discord
from discord.ext import commands
from flask import Flask

TOKEN = os.environ.get("DISCORD_TOKEN")
PORT = int(os.environ.get("PORT", 10000))

if not TOKEN:
    raise ValueError("DISCORD_TOKEN が設定されていません")

PATTERN = re.compile(r"ゲイ|げい|gay", re.IGNORECASE)

# データベース
db = sqlite3.connect("gay_count.db", check_same_thread=False)
lock = threading.Lock()

with lock:
    db.execute("""
        CREATE TABLE IF NOT EXISTS counts (
            user_id TEXT PRIMARY KEY,
            username TEXT,
            count INTEGER DEFAULT 0
        )
    """)
    db.commit()


def add_count(user_id, username, amount):
    with lock:
        db.execute("""
            INSERT INTO counts VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
            username = excluded.username,
            count = count + excluded.count
        """, (str(user_id), username, amount))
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
            SELECT username, count FROM counts
            ORDER BY count DESC LIMIT 10
        """).fetchall()


# Discord Bot
intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def on_ready():
    print(f"起動完了: {bot.user}")
    try:
        await bot.tree.sync()
    except Exception as e:
        print(f"同期エラー: {e}")


@bot.event
async def on_message(message):
    if message.author.bot:
        return

    amount = len(PATTERN.findall(message.content))

    if amount:
        add_count(
            message.author.id,
            message.author.display_name,
            amount
        )
        print(f"{message.author}: +{amount}")

    await bot.process_commands(message)


@bot.tree.command(name="gaycount", description="自分のカウントを確認")
async def gaycount(interaction: discord.Interaction):
    count = get_count(interaction.user.id)
    await interaction.response.send_message(
        f"🌈 {interaction.user.mention} のゲイカウント：**{count}回**"
    )


@bot.tree.command(name="gayranking", description="ランキングを確認")
async def gayranking(interaction: discord.Interaction):
    ranking = get_ranking()

    if not ranking:
        await interaction.response.send_message("まだ記録がありません！")
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = []

    for i, (name, count) in enumerate(ranking):
        medal = medals[i] if i < 3 else f"{i + 1}位"
        lines.append(f"{medal} **{name}**：{count}回")

    await interaction.response.send_message(
        "🌈 **ゲイカウントランキング**\n" + "\n".join(lines)
    )


# Render用HTTPサーバー
app = Flask(__name__)


@app.route("/")
def home():
    return "Discord Gay Counter Bot is running!"


@app.route("/health")
def health():
    return {"status": "ok"}


def run_http():
    app.run(host="0.0.0.0", port=PORT)


async def main():
    threading.Thread(target=run_http, daemon=True).start()

    async with bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
