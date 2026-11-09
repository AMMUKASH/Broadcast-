import asyncio
import os
import sys

from hydrogram import Client, filters
from hydrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from hydrogram.errors import SessionPasswordNeeded
from config import API_ID, API_HASH, OWNER_ID, BOT_TOKEN, START_IMG, SESSION_DIR
from keep_alive import keep_alive

# Sabse pehle Flask keep-alive server start karein
keep_alive()

clients = []
login_states = {}
app = None

async def start_clients():
    """Startup par sabhi saved userbot session files ko load karta hai"""
    global clients
    clients.clear()
    if not os.path.exists(SESSION_DIR):
        return
    
    for filename in os.listdir(SESSION_DIR):
        if filename.endswith(".session"):
            session_name = filename[:-8]
            session_path = os.path.join(SESSION_DIR, session_name)
            client = Client(session_path, api_id=API_ID, api_hash=API_HASH)
            try:
                await client.start()
                clients.append(client)
                print(f"[+] Loaded session: {session_name}")
            except Exception as e:
                print(f"[-] Failed session {session_name}: {e}")

async def main():
    global app
    print("[*] Starting Bot Initialization...")
    
    app = Client(
        "bot_controller",
        api_id=API_ID,
        api_hash=API_HASH,
        bot_token=BOT_TOKEN
    )

    @app.on_message(filters.user(OWNER_ID) & filters.command("start"))
    async def start_cmd(client: Client, message: Message):
        print(f"[*] Received /start command from Owner ID: {message.from_user.id}")
        welcome_caption = (
            "✨ **ʙʀᴏᴀᴅᴄᴀsᴛ ᴍᴀsᴛᴇʀ ᴄᴏɴᴛʀᴏʟ ᴘᴀɴᴇʟ** ✨\n\n"
            "⚡ **ᴍᴏᴅᴇ:** ʙᴏᴛ ᴛᴏᴋᴇɴ + ᴜʟᴛʀᴀ-ꜰᴀsᴛ ᴄᴏɴᴄᴜʀʀᴇɴᴛ\n\n"
            "┏ ⚙️ **sʏsᴛᴇᴍ sᴛᴀᴛᴜs:** ᴏɴʟɪɴᴇ (ʀᴜɴɴɪɴɢ)\n"
            f"┣ 📱 **ᴀᴄᴛɪᴠᴇ ᴀᴄᴄᴏᴜɴᴛs:** `{len(clients)}`\n"
            "┗ 🚀 **sᴘᴇᴇᴅ:** ᴍᴀxɪᴍɪᴢᴇᴅ (ᴘᴀʀᴀʟʟᴇʟ ᴇxᴇᴄᴜᴛɪᴏɴ)\n\n"
            "_ᴄʜᴏᴏsᴇ ᴀɴ ᴏᴘᴛɪᴏɴ ʙᴇʟᴏᴡ ᴛᴏ ᴘʀᴏᴄᴇᴇᴅ:_"
        )
        
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", callback_data="add_account"),
             InlineKeyboardButton("📱 ᴀᴄᴄᴏᴜɴᴛs ʟɪsᴛ", callback_data="accounts_list")],
            [InlineKeyboardButton("📊 sᴛᴀᴛs", callback_data="stats"),
             InlineKeyboardButton("📚 ɢᴜɪᴅᴇ & ʜᴇʟᴘ", callback_data="guide")],
            [InlineKeyboardButton("🗑️ ʀᴇᴍᴏᴠᴇ ᴀʟʟ", callback_data="remove_all_cb"),
             InlineKeyboardButton("🔄 ᴜᴘᴅᴀᴛᴇ ᴀʟʟ", callback_data="update_all_cb")],
            [InlineKeyboardButton("🛠️ ᴍᴇɴᴜ", callback_data="menu")]
        ])
        
        # Safe image sending with automatic fallback to text message
        sent = False
        if START_IMG:
            try:
                await message.reply_photo(photo=START_IMG, caption=welcome_caption, reply_markup=keyboard)
                sent = True
            except Exception as e:
                print(f"[-] Failed to send start photo, falling back to text: {e}")
                
        if not sent:
            await message.reply(welcome_caption, reply_markup=keyboard)

    @app.on_callback_query(filters.user(OWNER_ID))
    async def callback_handler(client: Client, callback: CallbackQuery):
        data = callback.data

        if data == "add_account":
            try:
                await callback.message.edit_caption(
                    caption=(
                        "📲 **sᴇɴᴅ ʏᴏᴜʀ ᴘʜᴏɴᴇ ɴᴜᴍʙᴇʀ ᴡɪᴛʜ ᴄᴏᴜɴᴛʀʏ ᴄᴏᴅᴇ**\n\n"
                        "_ᴇxᴀᴍᴘʟᴇ:_ `+91xxxxxxxxxx`"
                    ),
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")]])
                )
            except Exception:
                await callback.message.reply(
                    "📲 **sᴇɴᴅ ʏᴏᴜʀ ᴘʜᴏɴᴇ ɴᴜᴍʙᴇʀ ᴡɪᴛʜ ᴄᴏᴜɴᴛʀʏ ᴄᴏᴅᴇ**\n\n"
                    "_ᴇxᴀᴍᴘʟᴇ:_ `+91xxxxxxxxxx`",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")]])
                )
            login_states[callback.from_user.id] = {"step": "waiting_phone"}
            await callback.answer()

        elif data == "accounts_list":
            await send_accounts_history(callback.message, is_callback=True)
            await callback.answer()

        elif data == "stats":
            stats_text = (
                f"📊 **sʏsᴛᴇᴍ sᴛᴀᴛɪsᴛɪᴄs**\n\n"
                f"• **ʟᴏɢɢᴇᴅ-ɪɴ ᴀᴄᴄᴏᴜɴᴛs:** `{len(clients)}`\n"
                f"• **ᴏᴡɴᴇʀ ɪᴅ:** `{OWNER_ID}`\n"
                f"• **ᴀᴜᴛʜᴇɴᴛɪᴄᴀᴛɪᴏɴ:** ʙᴏᴛ ᴛᴏᴋᴇɴ\n"
                f"• **sᴛᴀᴛᴜs:** ʀᴜɴɴɪɴɢ sᴍᴏᴏᴛʜʟʏ & ғᴀsᴛ"
            )
            keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")]])
            try:
                await callback.message.edit_caption(caption=stats_text, reply_markup=keyboard)
            except Exception:
                await callback.message.reply(stats_text, reply_markup=keyboard)
            await callback.answer()

        elif data == "remove_all_cb":
            await execute_remove_all(callback.message)
            await callback.answer()

        elif data == "update_all_cb":
            try:
                await callback.message.edit_caption(caption="🔄 **ᴜᴘᴅᴀᴛɪɴɢ ᴀɴᴅ ʀᴇsᴛᴀʀᴛɪɴɢ sʏsᴛᴇᴍ...**")
            except Exception:
                await callback.message.reply("🔄 **ᴜᴘᴅᴀᴛɪɴɢ ᴀɴᴅ ʀᴇsᴛᴀʀᴛɪɴɢ sʏsᴛᴇᴍ...**")
            await restart_bot()

        elif data == "guide":
            guide_text = (
                "📚 **ᴄᴏᴍᴘʟᴇᴛᴇ ᴜsᴇʀ ɢᴜɪᴅᴇ**\n\n"
                "1️⃣ **ᴀᴅᴅɪɴɢ ᴀᴄᴄᴏᴜɴᴛs:** Click `➕ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ`, send phone number, OTP (`1 2 3 4 5`), and 2FA password.\n"
                "2️⃣ **ᴀᴄᴄᴏᴜɴᴛs ʟɪsᴛ:** Use `/accounts` or button to view all active logged-in accounts.\n"
                "3️⃣ **ʀᴇᴍᴏᴠɪɴɢ ᴀʟʟ:** Use `/remove_all` to logout & delete all accounts instantly.\n"
                "4️⃣ **ʙʀᴏᴀᴅᴄᴀsᴛɪɴɢ:** Send any message/media directly to auto-broadcast via all accounts simultaneously!"
            )
            keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")]])
            try:
                await callback.message.edit_caption(caption=guide_text, reply_markup=keyboard)
            except Exception:
                await callback.message.reply(guide_text, reply_markup=keyboard)
            await callback.answer()

        elif data == "menu":
            menu_text = (
                "🛠️ **ᴀᴅᴠᴀɴᴄᴇᴅ ᴄᴏɴᴛʀᴏʟ ᴍᴇɴᴜ**\n\n"
                "• `/start` - ᴏᴘᴇɴ ᴍᴀɪɴ ᴘᴀɴᴇʟ\n"
                "• `/addaccount` - ᴅɪʀᴇᴄᴛ ʟᴏɢɪɴ\n"
                "• `/accounts` - ᴠɪᴇᴡ ᴀʟʟ ʟᴏɢɢᴇᴅ-ɪɴ ᴀᴄᴄᴏᴜɴᴛs\n"
                "• `/remove_all` - ʟᴏɢᴏᴜᴛ ᴀʟʟ ᴀᴄᴄᴏᴜɴᴛs\n"
                "• `/update_all` - ʀᴇsᴛᴀʀᴛ / ᴜᴘᴅᴀᴛᴇ ʙᴏᴛ"
            )
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", callback_data="add_account")],
                [InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")]
            ])
            try:
                await callback.message.edit_caption(caption=menu_text, reply_markup=keyboard)
            except Exception:
                await callback.message.reply(menu_text, reply_markup=keyboard)
            await callback.answer()

        elif data == "back_home":
            welcome_caption = (
                "✨ **ʙʀᴏᴀᴅᴄᴀsᴛ ᴍᴀsᴛᴇʀ ᴄᴏɴᴛʀᴏʟ ᴘᴀɴᴇʟ** ✨\n\n"
                "⚡ **ᴍᴏᴅᴇ:** ʙᴏᴛ ᴛᴏᴋᴇɴ + ᴜʟᴛʀᴀ-ꜰᴀsᴛ ᴄᴏɴᴄᴜʀʀᴇɴᴛ\n\n"
                "┏ ⚙️ **sʏsᴛᴇᴍ sᴛᴀᴛᴜs:** ᴏɴʟɪɴᴇ (ʀᴜɴɴɪɴɢ)\n"
                f"┣ 📱 **ᴀᴄᴛɪᴠᴇ ᴀᴄᴄᴏᴜɴᴛs:** `{len(clients)}`\n"
                "┗ 🚀 **sᴘᴇᴇᴅ:** ᴍᴀxɪᴍɪᴢᴇᴅ (ᴘᴀʀᴀʟʟᴇʟ ᴇxᴇᴄᴜᴛɪᴏɴ)\n\n"
                "_ᴄʜᴏᴏsᴇ ᴀɴ ᴏᴘᴛɪᴏɴ ʙᴇʟᴏᴡ ᴛᴏ ᴘʀᴏᴄᴇᴇᴅ:_"
            )
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", callback_data="add_account"),
                 InlineKeyboardButton("📱 ᴀᴄᴄᴏᴜɴᴛs ʟɪsᴛ", callback_data="accounts_list")],
                [InlineKeyboardButton("📊 sᴛᴀᴛs", callback_data="stats"),
                 InlineKeyboardButton("📚 ɢᴜɪᴅᴇ & ʜᴇʟᴘ", callback_data="guide")],
                [InlineKeyboardButton("🗑️ ʀᴇᴍᴏᴠᴇ ᴀʟʟ", callback_data="remove_all_cb"),
                 InlineKeyboardButton("🔄 ᴜᴘᴅᴀᴛᴇ ᴀʟʟ", callback_data="update_all_cb")],
                [InlineKeyboardButton("🛠️ ᴍᴇɴᴜ", callback_data="menu")]
            ])
            try:
                await callback.message.edit_caption(caption=welcome_caption, reply_markup=keyboard)
            except Exception:
                await callback.message.reply(welcome_caption, reply_markup=keyboard)
            await callback.answer()

    @app.on_message(filters.user(OWNER_ID) & filters.command("accounts"))
    async def accounts_cmd(client: Client, message: Message):
        await send_accounts_history(message, is_callback=False)

    async def send_accounts_history(message: Message, is_callback: bool = False):
        if not clients:
            text = "⚠️ **No active accounts found!**\n\nUse `/addaccount` to login accounts."
        else:
            text = f"📱 **ᴀᴄᴛɪᴠᴇ ʟᴏɢɢᴇᴅ-ɪɴ ᴀᴄᴄᴏᴜɴᴛs ({len(clients)}):**\n\n"
            for idx, acc in enumerate(clients, 1):
                try:
                    me = await acc.get_me()
                    name = f"{me.first_name or ''} {me.last_name or ''}".strip()
                    username = f"@{me.username}" if me.username else "No Username"
                    phone = f"+{me.phone_number}" if hasattr(me, "phone_number") and me.phone_number else "Hidden/Unknown"
                    text += f"┏ **#{idx}**\n┣ 👤 **ɴᴀᴍᴇ:** {name}\n┣ 🆔 **ᴜsᴇʀɴᴀᴍᴇ:** {username}\n┗ 📞 **ᴘʜᴏɴᴇ:** `{phone}`\n\n"
                except Exception:
                    text += f"┏ **#{idx}**\n┗ ⚠️ Session active but info fetch failed.\n\n"

        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")]])
        
        if is_callback:
            try:
                await message.edit_caption(caption=text, reply_markup=keyboard)
            except Exception:
                await message.reply(text, reply_markup=keyboard)
        else:
            await message.reply(text, reply_markup=keyboard)

    @app.on_message(filters.user(OWNER_ID) & filters.command("addaccount"))
    async def add_account_cmd(client: Client, message: Message):
        await message.reply(
            "📲 **sᴇɴᴅ ʏᴏᴜʀ ᴘʜᴏɴᴇ ɴᴜᴍʙᴇʀ ᴡɪᴛʜ ᴄᴏᴜɴᴛʀʏ ᴄᴏᴅᴇ**\n\n"
            "_ᴇxᴀᴍᴘʟᴇ:_ `+91xxxxxxxxxx`"
        )
        login_states[message.from_user.id] = {"step": "waiting_phone"}

    @app.on_message(filters.user(OWNER_ID) & filters.command("remove_all"))
    async def remove_all_cmd(client: Client, message: Message):
        await execute_remove_all(message)

    async def execute_remove_all(message: Message):
        global clients
        count = len(clients)
        for acc in clients:
            try:
                await acc.stop()
            except Exception:
                pass
        clients.clear()

        if os.path.exists(SESSION_DIR):
            for filename in os.listdir(SESSION_DIR):
                if filename.endswith(".session") or filename.endswith(".session-journal"):
                    try:
                        os.remove(os.path.join(SESSION_DIR, filename))
                    except Exception:
                        pass

        await message.reply(f"🗑️ **ᴀʟʟ ᴀᴄᴄᴏᴜɴᴛs ʀᴇᴍᴏᴠᴇᴅ & ʟᴏɢɢᴇᴅ ᴏᴜᴛ!**\n\n• **ᴄʟᴇᴀʀᴇᴅ sᴇssɪᴏɴs:** `{count}`")

    @app.on_message(filters.user(OWNER_ID) & filters.command("update_all"))
    async def update_all_cmd(client: Client, message: Message):
        await message.reply("🔄 **ᴜᴘᴅᴀᴛɪɴɢ sʏsᴛᴇᴍ & ʀᴇʟᴏᴀᴅɪɴɢ ᴀᴄᴄᴏᴜɴᴛs...**")
        await restart_bot()

    async def restart_bot():
        python = sys.executable
        os.execl(python, python, *sys.argv)

    @app.on_message(filters.user(OWNER_ID) & ~filters.command(["start", "addaccount", "accounts", "remove_all", "update_all"]))
    async def handle_login_steps(client: Client, message: Message):
        user_id = message.from_user.id
        if user_id not in login_states:
            await handle_ultra_fast_broadcast(client, message)
            return

        state = login_states[user_id]
        step = state.get("step")

        if step == "waiting_phone":
            phone_number = message.text.strip()
            state["phone_number"] = phone_number
            
            session_name = f"acc_{phone_number.replace('+', '')}"
            state["session_name"] = session_name
            session_path = os.path.join(SESSION_DIR, session_name)
            
            temp_client = Client(session_path, api_id=API_ID, api_hash=API_HASH)
            state["temp_client"] = temp_client

            try:
                await temp_client.connect()
                sent_code = await temp_client.send_code(phone_number)
                state["phone_code_hash"] = sent_code.phone_code_hash
                state["step"] = "waiting_otp"
                await message.reply("📩 **ᴇɴᴛᴇʀ ᴏᴛᴘ ᴡɪᴛʜ sᴘᴀᴄᴇs**\n\n_ᴇxᴀᴍᴘʟᴇ:_ `1 2 3 4 5`")
            except Exception as e:
                await message.reply(f"❌ **Error:** `{e}`")
                login_states.pop(user_id, None)

        elif step == "waiting_otp":
            otp_code = message.text.replace(" ", "").strip()
            temp_client = state["temp_client"]
            phone_number = state["phone_number"]
            phone_code_hash = state["phone_code_hash"]

            try:
                await temp_client.sign_in(phone_number, phone_code_hash, otp_code)
                await finalize_login(message, temp_client, state["session_name"])
            except SessionPasswordNeeded:
                state["step"] = "waiting_2fa"
                await message.reply("🔐 **ᴇɴᴛᴇʀ ᴛᴡᴏ-sᴛᴇᴘ ᴘᴀssᴡᴏʀᴅ**")
            except Exception as e:
                await message.reply(f"❌ **OTP Error:** `{e}`\nSession cancelled. Use `/start` to restart.")
                await temp_client.disconnect()
                login_states.pop(user_id, None)

        elif step == "waiting_2fa":
            password = message.text.strip()
            temp_client = state["temp_client"]

            try:
                await temp_client.check_password(password)
                await finalize_login(message, temp_client, state["session_name"])
            except Exception as e:
                await message.reply(f"❌ **2FA Error:** `{e}`\nSession cancelled. Use `/start` to restart.")
                await temp_client.disconnect()
                login_states.pop(user_id, None)

    async def finalize_login(message: Message, temp_client: Client, session_name: str):
        clients.append(temp_client)
        login_states.pop(message.from_user.id, None)
        await message.reply(
            f"✅ **ᴀᴄᴄᴏᴜɴᴛ sᴜᴄᴄᴇssꜰᴜʟʟʏ ᴀᴅᴅᴇᴅ & ʟᴏɢɢᴇᴅ ɪɴ!**\n\n"
            f"• **sᴇssɪᴏɴ:** `{session_name}`\n"
            f"• **ᴛᴏᴛᴀʟ ᴀᴄᴛɪᴠᴇ ᴀᴄᴄᴏᴜɴᴛs:** `{len(clients)}`"
        )

    async def broadcast_for_account(acc, message):
        success = 0
        fail = 0
        broadcast_text = message.text or message.caption or ""
        
        try:
            async for dialog in acc.get_dialogs():
                chat_id = dialog.chat.id
                chat_type = str(dialog.chat.type)

                if chat_type in ["GROUP", "SUPERGROUP", "CHANNEL", "PRIVATE"]:
                    try:
                        if message.media:
                            await acc.copy_message(chat_id=chat_id, from_chat_id=message.chat.id, message_id=message.id)
                        else:
                            await acc.send_message(chat_id=chat_id, text=broadcast_text)
                        success += 1
                    except Exception:
                        fail += 1
        except Exception as e:
            print(f"[-] Account broadcast error: {e}")
            
        return success, fail

    async def handle_ultra_fast_broadcast(client: Client, message: Message):
        if message.text and message.text.startswith("/"):
            return

        if not clients:
            await message.reply("⚠️ **No active accounts found!** Please add an account first using `/addaccount`.")
            return

        status_msg = await message.reply("⚡ **ʀᴇɴᴅᴇʀ ᴜʟᴛʀᴀ-ꜰᴀsᴛ ʙʀᴏᴀᴅᴄᴀsᴛ sᴛᴀʀᴛᴇᴅ...**")
        print(f"[*] Starting ultra-fast broadcast across {len(clients)} accounts in parallel...")

        tasks = [broadcast_for_account(acc, message) for acc in clients]
        results = await asyncio.gather(*tasks)

        total_success = sum(r[0] for r in results)
        total_fail = sum(r[1] for r in results)

        await status_msg.edit(
            f"🚀 **ʙʀᴏᴀᴅᴄᴀsᴛ ᴄᴏᴍᴘʟᴇᴛᴇᴅ sᴜᴄᴄᴇssꜰᴜʟʟʏ!**\n\n"
            f"• **ᴀᴄᴛɪᴠᴇ ᴀᴄᴄᴏᴜɴᴛs ᴜsᴇᴅ:** `{len(clients)}`\n"
            f"• **ᴛᴏᴛᴀʟ sᴜᴄᴄᴇss:** `{total_success}`\n"
            f"• **ꜰᴀɪʟᴇᴅ / ʀᴇsᴛʀɪᴄᴛᴇᴅ:** `{total_fail}`"
        )

    await app.start()
    print("[*] Bot Controller Started successfully.")
    await start_clients()
    print(f"[*] Total loaded broadcast accounts: {len(clients)}")
    await asyncio.Event().wait()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("[!] Bot stopped manually.")
