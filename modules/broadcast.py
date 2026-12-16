import asyncio
import random

from pyrogram.enums import ChatType
from pyrogram.errors import FloodWait
from pyrogram.types import Message

from utils.storage import get_clients_for_user


async def run_broadcast(message: Message, user_id: int, target_msg: Message, target_mode: str = "groups"):
    my_clients = get_clients_for_user(user_id)
    status = await message.reply("🚀 **ʙʀᴏᴀᴅᴄᴀsᴛ sᴛᴀʀᴛᴇᴅ...**")
    sent, failed = 0, 0
    allowed_types = (
        {ChatType.GROUP, ChatType.SUPERGROUP}
        if target_mode == "groups"
        else {ChatType.GROUP, ChatType.SUPERGROUP, ChatType.PRIVATE}
    )

    for acc in my_clients:
        async for dialog in acc.get_dialogs():
            if dialog.chat.type in allowed_types:
                try:
                    await target_msg.copy(dialog.chat.id)
                    sent += 1
                    await asyncio.sleep(random.uniform(1.5, 2.8))
                except FloodWait as fw:
                    await asyncio.sleep(fw.value + 1)
                except Exception:
                    failed += 1

    await status.edit(f"✅ **ʙʀᴏᴀᴅᴄᴀsᴛ ᴅᴏɴᴇ!**\n• **sᴇɴᴛ:** `{sent}`\n• **ꜰᴀɪʟᴇᴅ:** `{failed}`")
