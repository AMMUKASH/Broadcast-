import asyncio
import threading

from flask import Flask
from pyrogram import Client, idle

import config
from modules.accounts import start_all_user_clients, stop_all_clients
from modules.handlers import register_handlers
from modules.promo_joiner import register_promo_watcher

flask_app = Flask(__name__)


@flask_app.route("/")
def home():
    return "Bot is alive and running!", 200


@flask_app.route("/health")
def health():
    return "OK", 200


def run_flask():
    flask_app.run(
        host="0.0.0.0", port=config.PORT, debug=False, use_reloader=False
    )


async def _load_sessions_and_watcher(bot_app: Client):
    await start_all_user_clients()
    register_promo_watcher(bot_app)
    print("[+] All user sessions & promo watcher ready!")


async def main():
    threading.Thread(target=run_flask, daemon=True).start()

    if config.PYTGCALLS_IMPORT_ERROR:
        print(
            "[!] Warning: PyTgCalls not available ->"
            f" {config.PYTGCALLS_IMPORT_ERROR}"
        )

    if getattr(config, "MONGO_IMPORT_ERROR", None):
        print(f"[!] Warning: MongoDB not available -> {config.MONGO_IMPORT_ERROR}")
    elif getattr(config, "MONGO_DB", None) is not None:
        print("[+] MongoDB storage connected!")

    app = Client(
        "bot_controller",
        api_id=config.API_ID,
        api_hash=config.API_HASH,
        bot_token=config.BOT_TOKEN,
        workdir=config.SESSION_DIR,
    )

    register_handlers(app)
    await app.start()
    print("[+] Bot Controller is Online! Loading user sessions...")

    # Load user sessions & start promo watcher in background so bot responds immediately
    asyncio.create_task(_load_sessions_and_watcher(app))

    await idle()
    await stop_all_clients()
    await app.stop()


if __name__ == "__main__":
    config.MAIN_LOOP.run_until_complete(main())
