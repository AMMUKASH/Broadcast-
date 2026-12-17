import os
import sys

from pyrogram import Client, filters
from pyrogram.enums import ChatType
from pyrogram.errors import SessionPasswordNeeded
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

import config
from modules.accounts import (
    execute_remove_all,
    finalize_logged_in_session,
    reload_all_user_clients,
    stop_all_clients,
    stop_user_clients,
)
from modules.broadcast import run_broadcast
from modules.promo_joiner import (
    scan_and_request_from_chat,
    start_live_promo_watch,
    watched_promo_chats,
)
from modules.vc import execute_vc_join_all, execute_vc_left_all
from utils.buttons import BTN_BLUE, BTN_RED, styled_btn
from utils.storage import (
    access_data,
    get_all_clients_flat,
    get_clients_for_user,
    get_sudo_users,
    is_authorized,
    save_access_data,
    unregister_all_user_sessions,
)


def _authorized_filter(_, __, update) -> bool:
    user = getattr(update, "from_user", None)
    return bool(user and is_authorized(user.id))


auth_filter = filters.create(_authorized_filter)


def main_panel_caption(user_id: int) -> str:
    my_accounts = len(get_clients_for_user(user_id))
    my_vcs = len(config.active_vcs.get(user_id, set()))
    role = "ᴏᴡɴᴇʀ" if user_id == config.OWNER_ID else "sᴜᴅᴏ ᴜsᴇʀ"
    return (
        "✨ **ʙʀᴏᴀᴅᴄᴀsᴛ & ᴠᴄ ᴍᴀsᴛᴇʀ ᴘᴀɴᴇʟ** ✨\n\n"
        f"👑 **ʀᴏʟᴇ:** `{role}`\n"
        "⚡ **ᴍᴏᴅᴇ:** ᴘᴇʀ-ᴜsᴇʀ ɪsᴏʟᴀᴛᴇᴅ + ᴍᴀɴᴜᴀʟ ᴄᴏᴍᴍᴀɴᴅ\n\n"
        "┏ ⚙️ **sʏsᴛᴇᴍ sᴛᴀᴛᴜs:** ᴏɴʟɪɴᴇ (ʀᴜɴɴɪɴɢ)\n"
        f"┣ 📱 **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{my_accounts}`\n"
        f"┣ 🎙️ **ʏᴏᴜʀ ᴀᴄᴛɪᴠᴇ ᴠᴄs:** `{my_vcs}`\n"
        "┗ 🚀 **sᴘᴇᴇᴅ:** ᴍᴀxɪᴍɪᴢᴇᴅ\n\n"
        "_ᴄʜᴏᴏsᴇ ᴀɴ ᴏᴘᴛɪᴏɴ ʙᴇʟᴏᴡ ᴛᴏ ᴘʀᴏᴄᴇᴇᴅ:_"
    )


def main_panel_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            styled_btn("➕ ᴀᴅᴅ ᴀᴄᴄ", "add_account", BTN_BLUE),
            styled_btn("📱 ᴀᴄᴄᴏᴜɴᴛs", "accounts_list", BTN_BLUE),
        ],
        [
            styled_btn("🎙️ ᴊᴏɪɴ ᴠᴄ", "vc_join_cb", BTN_BLUE),
            styled_btn("🔇 ʟᴇᴀᴠᴇ ᴠᴄ", "vc_left_cb", BTN_BLUE),
            styled_btn("🗑️ ʀᴇᴍᴏᴠᴇ", "remove_all_cb", BTN_RED),
        ],
        [
            styled_btn("📊 sᴛᴀᴛs", "stats", BTN_BLUE),
            styled_btn("📚 ɢᴜɪᴅᴇ", "guide", BTN_BLUE),
            styled_btn("🛠️ ᴍᴇɴᴜ", "menu_cb", BTN_BLUE),
        ],
        [
            styled_btn("⚡ ᴄᴏɴᴛʀᴏʟs ?", "menu_cb", BTN_BLUE),
        ],
        [
            styled_btn("✖ ᴄʟᴏsᴇ", "close_panel", BTN_RED),
        ],
    ]
    return InlineKeyboardMarkup(rows)


async def send_or_edit(
    message: Message, text: str, reply_markup=None, is_callback: bool = False
):
    if is_callback:
        try:
            if message.photo or message.caption:
                await message.edit_caption(caption=text, reply_markup=reply_markup)
            else:
                await message.edit_text(text=text, reply_markup=reply_markup)
            return
        except Exception:
            pass
    await message.reply(text, reply_markup=reply_markup)


async def send_accounts_history(
    message: Message, user_id: int, is_callback: bool = False
):
    my_clients = get_clients_for_user(user_id)
    if not my_clients:
        text = (
            "⚠️ **Aapka koi active account nahi hai!**\n\nUse `/addaccount` to"
            " login."
        )
    else:
        text = f"📱 **ʏᴏᴜʀ ᴀᴄᴛɪᴠᴇ ᴀᴄᴄᴏᴜɴᴛs ({len(my_clients)}):**\n\n"
        for idx, acc in enumerate(my_clients, 1):
            try:
                me = await acc.get_me()
                name = f"{me.first_name or ''} {me.last_name or ''}".strip()
                username = f"@{me.username}" if me.username else "No Username"
                text += (
                    f"┏ **#{idx}**\n┣ 👤 **ɴᴀᴍᴇ:** {name}\n┗ 🆔"
                    f" **ᴜsᴇʀɴᴀᴍᴇ:** {username}\n\n"
                )
            except Exception:
                text += (
                    f"┏ **#{idx}**\n┗ ⚠️ Session active but info fetch"
                    " failed.\n\n"
                )

    keyboard = InlineKeyboardMarkup(
        [[styled_btn("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", "back_home", BTN_RED)]]
    )
    await send_or_edit(
        message, text, reply_markup=keyboard, is_callback=is_callback
    )


def register_handlers(app: Client):
    @app.on_message(~auth_filter, group=0)
    async def unauthorized_msg(client: Client, message: Message):
        if message.chat.type == ChatType.PRIVATE:
            await message.reply(
                "⛔ **Access Denied!** Ye bot sirf Owner aur authorized Sudo"
                " users ke liye hai."
            )

    @app.on_callback_query(~auth_filter, group=0)
    async def unauthorized_cb(client: Client, callback: CallbackQuery):
        await callback.answer("⛔ Access Denied!", show_alert=True)

    @app.on_message(auth_filter & filters.command("start"), group=0)
    async def start_cmd(client: Client, message: Message):
        uid = message.from_user.id
        caption = main_panel_caption(uid)
        keyboard = main_panel_keyboard(uid)
        try:
            if config.START_IMG:
                await message.reply_photo(
                    photo=config.START_IMG,
                    caption=caption,
                    reply_markup=keyboard,
                )
            else:
                await message.reply(caption, reply_markup=keyboard)
        except Exception:
            await message.reply(caption, reply_markup=keyboard)

    # ================= OWNER SUDO COMMANDS =================

    @app.on_message(
        filters.user(config.OWNER_ID) & filters.command("addsudo"), group=0
    )
    async def add_sudo_cmd(client: Client, message: Message):
        target_id = None
        if message.reply_to_message and message.reply_to_message.from_user:
            target_id = message.reply_to_message.from_user.id
        elif len(message.command) > 1:
            arg = message.command[1].strip()
            if arg.lstrip("-").isdigit():
                target_id = int(arg)
            else:
                try:
                    u = await client.get_users(arg)
                    target_id = u.id
                except Exception:
                    pass

        if not target_id:
            await message.reply(
                "⚠️ **Usage:** `/addsudo <user_id ya @username>` ya kisi user"
                " ke message ko reply karein."
            )
            return

        if target_id == config.OWNER_ID:
            await message.reply("👑 Aap already **Owner** hain!")
            return

        sudos = access_data.setdefault("sudo_users", [])
        if target_id in sudos:
            await message.reply(
                f"ℹ️ User `{target_id}` pehle se Sudo list mein hai."
            )
            return

        sudos.append(target_id)
        save_access_data(access_data)
        await message.reply(
            f"✅ **Sudo Added!**\n\n• **User ID:** `{target_id}`"
        )

    @app.on_message(
        filters.user(config.OWNER_ID) & filters.command("rmsudo"), group=0
    )
    async def rm_sudo_cmd(client: Client, message: Message):
        target_id = None
        if message.reply_to_message and message.reply_to_message.from_user:
            target_id = message.reply_to_message.from_user.id
        elif len(message.command) > 1:
            arg = message.command[1].strip()
            if arg.lstrip("-").isdigit():
                target_id = int(arg)

        if not target_id:
            await message.reply(
                "⚠️ **Usage:** `/rmsudo <user_id>` ya kisi message ko reply"
                " karein."
            )
            return

        sudos = access_data.setdefault("sudo_users", [])
        if target_id not in sudos:
            await message.reply(f"⚠️ User `{target_id}` Sudo list mein nahi hai.")
            return

        sudos.remove(target_id)
        save_access_data(access_data)
        old_sessions = list(config.user_clients.get(target_id, {}).keys())
        await stop_user_clients(target_id, clear_vc_state=True)
        unregister_all_user_sessions(target_id)
        for sname in old_sessions:
            for ext in (".session", ".session-journal"):
                p = os.path.join(config.SESSION_DIR, f"{sname}{ext}")
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
        await message.reply(f"🗑️ **Sudo Removed:** `{target_id}`")

    @app.on_message(
        filters.user(config.OWNER_ID) & filters.command("sudolist"), group=0
    )
    async def sudo_list_cmd(client: Client, message: Message):
        sudos = access_data.get("sudo_users", [])
        if not sudos:
            await message.reply(
                "📋 **Sudo List khali hai.**\nUse `/addsudo <user_id>`"
            )
            return
        lines = [
            f"👑 **ᴏᴡɴᴇʀ:** `{config.OWNER_ID}`\n\n🛡️ **sᴜᴅᴏ ᴜsᴇʀs"
            f" ({len(sudos)}):**"
        ]
        for idx, uid in enumerate(sudos, 1):
            lines.append(
                f"{idx}. `{uid}` — 📱 Accounts:"
                f" `{len(get_clients_for_user(uid))}`"
            )
        await message.reply("\n".join(lines))

    @app.on_message(
        filters.user(config.OWNER_ID) & filters.command("update_all"), group=0
    )
    async def update_all_cmd(client: Client, message: Message):
        await message.reply(
            "⚡ **ꜰᴀsᴛ ᴜᴘᴅᴀᴛɪɴɢ & ʀᴇʟᴏᴀᴅɪɴɢ ᴀʟʟ ᴀᴄᴄᴏᴜɴᴛs...**"
        )
        await stop_all_clients()
        await app.stop()
        os.execv(sys.executable, [sys.executable, *sys.argv])

    # ================= CALLBACK HANDLER =================

    @app.on_callback_query(auth_filter, group=0)
    async def callback_handler(client: Client, callback: CallbackQuery):
        uid = callback.from_user.id
        data = callback.data
        back_kb = InlineKeyboardMarkup(
            [[styled_btn("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", "back_home", BTN_RED)]]
        )

        if data == "close_panel":
            await callback.message.delete()
            await callback.answer("Closed!")
            return
        elif data == "add_account":
            await send_or_edit(
                callback.message,
                (
                    "📲 **sᴇɴᴅ ʏᴏᴜʀ ᴘʜᴏɴᴇ ɴᴜᴍʙᴇʀ ᴡɪᴛʜ ᴄᴏᴜɴᴛʀʏ ᴄᴏᴅᴇ**\n\n_ᴇxᴀᴍᴘʟᴇ:_"
                    " `+91xxxxxxxxxx`"
                ),
                reply_markup=back_kb,
                is_callback=True,
            )
            config.login_states[uid] = {"step": "waiting_phone"}
            await callback.answer()
        elif data == "accounts_list":
            await send_accounts_history(
                callback.message, uid, is_callback=True
            )
            await callback.answer()
        elif data == "vc_join_cb":
            await callback.answer("Joining VCs...")
            await execute_vc_join_all(callback.message, uid)
        elif data == "vc_left_cb":
            await callback.answer("Leaving VCs...")
            await execute_vc_left_all(callback.message, uid)
        elif data == "stats":
            my_accs = len(get_clients_for_user(uid))
            my_vcs = len(config.active_vcs.get(uid, set()))
            stats_text = (
                "📊 **ʏᴏᴜʀ sʏsᴛᴇᴍ sᴛᴀᴛɪsᴛɪᴄs**\n\n"
                f"• **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{my_accs}`\n"
                f"• **ʏᴏᴜʀ ᴀᴄᴛɪᴠᴇ ᴠᴄs:** `{my_vcs}`\n"
                f"• **ʏᴏᴜʀ ɪᴅ:** `{uid}`"
            )
            if uid == config.OWNER_ID:
                stats_text += (
                    f"\n• **ᴛᴏᴛᴀʟ sᴜᴅᴏ ᴜsᴇʀs:** `{len(get_sudo_users())}`\n"
                    f"• **ɢʟᴏʙᴀʟ ᴀᴄᴄᴏᴜɴᴛs:** `{len(get_all_clients_flat())}`"
                )
            await send_or_edit(
                callback.message,
                stats_text,
                reply_markup=back_kb,
                is_callback=True,
            )
            await callback.answer()
        elif data == "remove_all_cb":
            await execute_remove_all(callback.message, uid)
            await callback.answer()
        elif data == "guide":
            guide_text = (
                "📚 **ᴄᴏᴍᴘʟᴇᴛᴇ ᴜsᴇʀ ɢᴜɪᴅᴇ**\n\n"
                "1️⃣ **ᴀᴅᴅɪɴɢ ᴀᴄᴄᴏᴜɴᴛs:** Click `➕ ᴀᴅᴅ ᴀᴄᴄ`, send phone number,"
                " OTP (`1 2 3 4 5`), and 2FA.\n"
                "2️⃣ **ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀsᴛ:** `/broadcast` ke baad message bhejein"
                " (sirf groups).\n"
                "3️⃣ **ᴘᴍ ʙʀᴏᴀᴅᴄᴀsᴛ:** `/broadcastpm` ke baad message bhejein"
                " (sirf private chats).\n"
                "4️⃣ **ꜰᴜʟʟ ʙʀᴏᴀᴅᴄᴀsᴛ:** `/broadcastall` (groups + private).\n"
                "5️⃣ **ᴘʀᴏᴍᴏ ᴊᴏɪɴ / ᴡᴀᴛᴄʜ:** `/promojoin` & `/promowatch`.\n"
                "6️⃣ **ᴠᴄ ᴊᴏɪɴ / ʟᴇᴀᴠᴇ:** `/vcjoinall` & `/vcleftall` ya buttons"
                " use karein.\n"
                "7️⃣ **ꜰᴀsᴛ ʀᴇʟᴏᴀᴅ:** `/updateaccs` se bina re-login ke accounts"
                " refresh karein."
            )
            await send_or_edit(
                callback.message,
                guide_text,
                reply_markup=back_kb,
                is_callback=True,
            )
            await callback.answer()
        elif data == "menu_cb":
            menu_text = (
                "🛠️ **ᴀᴅᴠᴀɴᴄᴇᴅ ᴄᴏɴᴛʀᴏʟ ᴍᴇɴᴜ**\n\n"
                "• `/start` - ᴏᴘᴇɴ ᴍᴀɪɴ ᴘᴀɴᴇʟ\n"
                "• `/addaccount` - ᴀᴅᴅ ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛ\n"
                "• `/accounts` - ᴠɪᴇᴡ ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs\n"
                "• `/updateaccs` - ꜰᴀsᴛ ʀᴇʟᴏᴀᴅ sᴀᴠᴇᴅ ᴀᴄᴄᴏᴜɴᴛs\n"
                "• `/broadcast` - ʙʀᴏᴀᴅᴄᴀsᴛ ᴛᴏ ɢʀᴏᴜᴘs\n"
                "• `/broadcastpm` - ʙʀᴏᴀᴅᴄᴀsᴛ ᴛᴏ ᴘʀɪᴠᴀᴛᴇ ᴄʜᴀᴛs (ᴘᴍ)\n"
                "• `/broadcastall` - ʙʀᴏᴀᴅᴄᴀsᴛ ᴛᴏ ɢʀᴏᴜᴘs + ᴘʀɪᴠᴀᴛᴇ\n"
                "• `/promojoin <link> [limit]` - sᴄᴀɴ & ʀᴇQᴜᴇsᴛ ʟɪɴᴋs\n"
                "• `/promowatch <link>` - ʟɪᴠᴇ ᴡᴀᴛᴄʜ ᴘʀᴏᴍᴏ ᴄʜᴀɴɴᴇʟ\n"
                "• `/promostop` - sᴛᴏᴘ ʟɪᴠᴇ ᴘʀᴏᴍᴏ ᴡᴀᴛᴄʜᴇʀ\n"
                "• `/vcjoinall` - ᴊᴏɪɴ & ᴍᴜᴛᴇ ᴠᴄ ɪɴ ɢʀᴏᴜᴘs\n"
                "• `/vcleftall` - ʟᴇᴀᴠᴇ ᴠᴄ ɪɴ ɢʀᴏᴜᴘs\n"
                "• `/remove_all` - ʟᴏɢᴏᴜᴛ ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs"
            )
            await send_or_edit(
                callback.message,
                menu_text,
                reply_markup=back_kb,
                is_callback=True,
            )
            await callback.answer()
        elif data == "back_home":
            await send_or_edit(
                callback.message,
                main_panel_caption(uid),
                reply_markup=main_panel_keyboard(uid),
                is_callback=True,
            )
            await callback.answer()

    # ================= USER COMMANDS =================

    @app.on_message(auth_filter & filters.command("accounts"), group=0)
    async def accounts_cmd(client: Client, message: Message):
        await send_accounts_history(
            message, message.from_user.id, is_callback=False
        )

    @app.on_message(auth_filter & filters.command("updateaccs"), group=0)
    async def update_accs_cmd(client: Client, message: Message):
        uid = message.from_user.id
        status_msg = await message.reply(
            "⚡ **ꜰᴀsᴛ ᴜᴘᴅᴀᴛɪɴɢ ᴀᴄᴄᴏᴜɴᴛs (ɴᴏ ʀᴇ-ʟᴏɢɪɴ)...**"
        )
        target_uid = (
            None
            if (
                uid == config.OWNER_ID
                and len(message.command) > 1
                and message.command[1].lower() == "all"
            )
            else uid
        )
        ok, total = await reload_all_user_clients(target_uid)
        scope = "ᴀʟʟ ᴜsᴇʀs" if target_uid is None else "ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs"
        try:
            await status_msg.edit(
                f"✅ **ᴀᴄᴄᴏᴜɴᴛs ᴜᴘᴅᴀᴛᴇᴅ ({scope})!**\n"
                f"• **ᴀᴄᴛɪᴠᴇ / ʀᴇʟᴏᴀᴅᴇᴅ:** `{ok}` / `{total}`"
            )
        except Exception:
            pass

    @app.on_message(auth_filter & filters.command("addaccount"), group=0)
    async def add_account_cmd(client: Client, message: Message):
        await message.reply(
            "📲 **sᴇɴᴅ ʏᴏᴜʀ ᴘʜᴏɴᴇ ɴᴜᴍʙᴇʀ ᴡɪᴛʜ ᴄᴏᴜɴᴛʀʏ ᴄᴏᴅᴇ**\n\n_ᴇxᴀᴍᴘʟᴇ:_"
            " `+91xxxxxxxxxx`"
        )
        config.login_states[message.from_user.id] = {"step": "waiting_phone"}

    @app.on_message(auth_filter & filters.command("vcjoinall"), group=0)
    async def vc_join_all_cmd(client: Client, message: Message):
        await execute_vc_join_all(message, message.from_user.id)

    @app.on_message(auth_filter & filters.command("vcleftall"), group=0)
    async def vc_left_all_cmd(client: Client, message: Message):
        await execute_vc_left_all(message, message.from_user.id)

    @app.on_message(auth_filter & filters.command("remove_all"), group=0)
    async def remove_all_cmd(client: Client, message: Message):
        await execute_remove_all(message, message.from_user.id)

    @app.on_message(auth_filter & filters.command("promojoin"), group=0)
    async def promo_join_cmd(client: Client, message: Message):
        uid = message.from_user.id
        if len(message.command) < 2:
            await message.reply(
                "⚠️ **Usage:** `/promojoin <promo_channel_username_ya_link>"
                " [limit]`\n_Example:_ `/promojoin https://t.me/+AbCdEfGh 30`"
            )
            return
        promo_source = message.command[1].strip()
        limit = 30
        if len(message.command) > 2 and message.command[2].isdigit():
            limit = max(5, min(100, int(message.command[2])))
        await scan_and_request_from_chat(
            message, uid, promo_source, limit=limit
        )

    @app.on_message(auth_filter & filters.command("promowatch"), group=0)
    async def promo_watch_cmd(client: Client, message: Message):
        uid = message.from_user.id
        if len(message.command) < 2:
            await message.reply(
                "⚠️ **Usage:** `/promowatch <promo_channel_username_ya_link>`"
            )
            return
        promo_source = message.command[1].strip()
        await start_live_promo_watch(message, uid, promo_source)

    @app.on_message(auth_filter & filters.command("promostop"), group=0)
    async def promo_stop_cmd(client: Client, message: Message):
        uid = message.from_user.id
        watched_promo_chats.pop(uid, None)
        await message.reply("🛑 **Live Promo Watcher stopped!**")

    @app.on_message(
        auth_filter
        & filters.command(["broadcast", "broadcastpm", "broadcastall"]),
        group=0,
    )
    async def broadcast_cmd(client: Client, message: Message):
        uid = message.from_user.id
        cmd_name = message.command[0].lower()
        if cmd_name == "broadcastall":
            mode = "all"
        elif cmd_name == "broadcastpm":
            mode = "pm"
        else:
            mode = "groups"

        if not get_clients_for_user(uid):
            await message.reply("⚠️ **Aapka koi active account nahi hai!**")
            return
        if message.reply_to_message:
            await run_broadcast(
                client,
                message,
                uid,
                message.reply_to_message,
                target_mode=mode,
            )
        else:
            config.pending_broadcasts[uid] = mode
            await message.reply(
                f"📢 **ʙʀᴏᴀᴅᴄᴀsᴛ ({mode.upper()})** — Ab apna message bhejein."
            )

    # ================= LOGIN & PENDING BROADCAST HANDLER =================

    @app.on_message(
        auth_filter
        & ~filters.command([
            "start",
            "addaccount",
            "accounts",
            "updateaccs",
            "broadcast",
            "broadcastpm",
            "broadcastall",
            "promojoin",
            "promowatch",
            "promostop",
            "vcjoinall",
            "vcleftall",
            "remove_all",
            "update_all",
            "addsudo",
            "rmsudo",
            "sudolist",
        ]),
        group=0,
    )
    async def handle_login_or_broadcast(client: Client, message: Message):
        user_id = message.from_user.id

        if user_id in config.pending_broadcasts:
            mode = config.pending_broadcasts.pop(user_id)
            await run_broadcast(
                client, message, user_id, message, target_mode=mode
            )
            return

        if user_id in config.login_states:
            state = config.login_states[user_id]
            step = state.get("step")

            if step == "waiting_phone":
                if not message.text:
                    await message.reply(
                        "❌ **Please send phone number as text.**"
                    )
                    return
                phone_number = message.text.strip()
                session_name = (
                    f"u{user_id}_acc_{phone_number.replace('+', '')}"
                )
                temp_client = Client(
                    name=session_name,
                    api_id=config.API_ID,
                    api_hash=config.API_HASH,
                    workdir=config.SESSION_DIR,
                )
                state.update({
                    "phone_number": phone_number,
                    "session_name": session_name,
                    "temp_client": temp_client,
                })

                try:
                    await temp_client.connect()
                    sent_code = await temp_client.send_code(phone_number)
                    state["phone_code_hash"] = sent_code.phone_code_hash
                    state["step"] = "waiting_otp"
                    await message.reply(
                        "📩 **ᴇɴᴛᴇʀ ᴏᴛᴘ ᴡɪᴛʜ sᴘᴀᴄᴇs**\n\n_ᴇxᴀᴍᴘʟᴇ:_ `1 2 3 4 5`"
                    )
                except Exception as e:
                    await message.reply(f"❌ **Error:** `{e}`")
                    await temp_client.disconnect()
                    config.login_states.pop(user_id, None)

            elif step == "waiting_otp":
                if not message.text:
                    await message.reply("❌ **Please send OTP as text.**")
                    return
                otp_code = message.text.replace(" ", "").strip()
                temp_client = state["temp_client"]
                try:
                    await temp_client.sign_in(
                        state["phone_number"],
                        state["phone_code_hash"],
                        otp_code,
                    )
                    await finalize_logged_in_session(
                        message, user_id, state["session_name"], temp_client
                    )
                except SessionPasswordNeeded:
                    state["step"] = "waiting_2fa"
                    await message.reply("🔐 **ᴇɴᴛᴇʀ ᴛᴡᴏ-sᴛᴇᴘ ᴘᴀssᴡᴏʀᴅ**")
                except Exception as e:
                    await message.reply(f"❌ **OTP Error:** `{e}`")
                    await temp_client.disconnect()
                    config.login_states.pop(user_id, None)

            elif step == "waiting_2fa":
                if not message.text:
                    await message.reply(
                        "❌ **Please send 2FA password as text.**"
                    )
                    return
                temp_client = state["temp_client"]
                try:
                    await temp_client.check_password(message.text.strip())
                    await finalize_logged_in_session(
                        message, user_id, state["session_name"], temp_client
                    )
                except Exception as e:
                    await message.reply(f"❌ **2FA Error:** `{e}`")
                    await temp_client.disconnect()
                    config.login_states.pop(user_id, None)
