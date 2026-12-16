import asyncio
import os
import random
import tempfile

from pyrogram import Client
from pyrogram.enums import ChatType
from pyrogram.errors import FloodWait
from pyrogram.types import Message

from utils.storage import get_clients_for_user


async def _send_copied_via_userbot(bot_client: Client, acc: Client, chat_id: int, target_msg: Message):
    """Sends a bot message through a userbot account reliably across groups/private chats."""
    try:
        await acc.get_chat(chat_id)
    except Exception:
        pass

    if target_msg.text and not target_msg.media:
        return await acc.send_message(
            chat_id,
            target_msg.text,
            entities=target_msg.entities,
            disable_web_page_preview=True,
        )

    tmp_path = None
    try:
        tmp_path = await bot_client.download_media(target_msg, file_name=tempfile.gettempdir() + "/")
        caption = target_msg.caption
        entities = target_msg.caption_entities

        if target_msg.photo and tmp_path:
            return await acc.send_photo(chat_id, tmp_path, caption=caption, caption_entities=entities)
        if target_msg.video and tmp_path:
            return await acc.send_video(chat_id, tmp_path, caption=caption, caption_entities=entities)
        if target_msg.animation and tmp_path:
            return await acc.send_animation(chat_id, tmp_path, caption=caption, caption_entities=entities)
        if target_msg.document and tmp_path:
            return await acc.send_document(chat_id, tmp_path, caption=caption, caption_entities=entities)
        if target_msg.audio and tmp_path:
            return await acc.send_audio(chat_id, tmp_path, caption=caption, caption_entities=entities)
        if target_msg.voice and tmp_path:
            return await acc.send_voice(chat_id, tmp_path, caption=caption, caption_entities=entities)
        if target_msg.sticker and tmp_path:
            return await acc.send_sticker(chat_id, tmp_path)

        fallback_text = caption or target_msg.text or "📢 Broadcast Message"
        return await acc.send_message(chat_id, fallback_text)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


async def run_broadcast(
    bot_client: Client,
    message: Message,
    user_id: int,
    target_msg: Message,
    target_mode: str = "groups",
):
    my_clients = get_clients_for_user(user_id)
    if not my_clients:
        await message.reply("⚠️ **Aapka koi active account nahi hai!**")
        return

    status = await message.reply(f"🚀 **ʙʀᴏᴀᴅᴄᴀsᴛ ({target_mode.upper()}) sᴛᴀʀᴛᴇᴅ...**")
    sent, failed = 0, 0
    last_error = None

    if target_mode == "groups":
        allowed_types = {ChatType.GROUP, ChatType.SUPERGROUP}
    elif target_mode == "pm":
        allowed_types = {ChatType.PRIVATE}
    else:
        allowed_types = {ChatType.GROUP, ChatType.SUPERGROUP, ChatType.PRIVATE}

    for acc in my_clients:
        targets = []
        try:
            async for dialog in acc.get_dialogs():
                if dialog.chat.type in allowed_types:
                    # Apne hi account (Saved Messages) ko skip karne ke liye check
                    if target_mode in {"pm", "all"} and dialog.chat.type == ChatType.PRIVATE:
                        if getattr(dialog.chat, "is_self", False):
                            continue
                    targets.append(dialog.chat.id)
        except Exception as e:
            last_error = f"Dialogs error: {e}"
            continue

        for chat_id in targets:
            try:
                await _send_copied_via_userbot(bot_client, acc, chat_id, target_msg)
                sent += 1
                await asyncio.sleep(random.uniform(1.5, 2.8))
            except FloodWait as fw:
                await asyncio.sleep(fw.value + 1)
                try:
                    await _send_copied_via_userbot(bot_client, acc, chat_id, target_msg)
                    sent += 1
                except Exception as e:
                    failed += 1
                    last_error = str(e)
            except Exception as e:
                failed += 1
                last_error = str(e)

    err_line = f"\n• **ʟᴀsᴛ ᴇʀʀᴏʀ:** `{last_error}`" if last_error and sent == 0 else ""
    await status.edit(
        f"✅ **ʙʀᴏᴀᴅᴄᴀsᴛ ({target_mode.upper()}) ᴅᴏɴᴇ!**\n"
        f"• **sᴇɴᴛ:** `{sent}`\n"
        f"• **ꜰᴀɪʟᴇᴅ:** `{failed}`{err_line}"
    )
