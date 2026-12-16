import asyncio
import random
import re

from pyrogram import Client, filters
from pyrogram.errors import FloodWait, InviteRequestSent, UserAlreadyParticipant
from pyrogram.types import Message

from utils.storage import get_clients_for_user

INVITE_PATTERN = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/(?:\+|joinchat/)[A-Za-z0-9_-]+",
    re.IGNORECASE,
)
PUBLIC_LINK_PATTERN = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/(?!\+|joinchat/)[A-Za-z0-9_]{5,}",
    re.IGNORECASE,
)

# user_id -> set of watched chat_ids (int or str)
watched_promo_chats: dict[int, set] = {}
# chat_id -> set of already processed links
processed_links: dict[object, set[str]] = {}
# active watcher handler reference
_watcher_registered = False


def extract_telegram_links(text: str) -> list[str]:
    if not text:
        return []
    invites = INVITE_PATTERN.findall(text)
    publics = PUBLIC_LINK_PATTERN.findall(text)
    seen = []
    for raw in invites + publics:
        clean = raw.strip().rstrip(").,]>\"'")
        if not clean.startswith("http"):
            clean = "https://" + clean
        if clean not in seen:
            seen.append(clean)
    return seen


async def _try_join_or_request(acc: Client, link: str) -> str:
    """Returns 'joined', 'requested', 'already', or 'failed'."""
    try:
        await acc.join_chat(link)
        return "joined"
    except InviteRequestSent:
        return "requested"
    except UserAlreadyParticipant:
        return "already"
    except FloodWait as fw:
        await asyncio.sleep(fw.value + 1)
        try:
            await acc.join_chat(link)
            return "joined"
        except InviteRequestSent:
            return "requested"
        except UserAlreadyParticipant:
            return "already"
        except Exception:
            return "failed"
    except Exception:
        return "failed"


async def _resolve_promo_peer(acc: Client, promo_source: str):
    """Joins promo channel if needed and returns chat_id."""
    if "t.me/+" in promo_source or "joinchat/" in promo_source:
        try:
            chat = await acc.join_chat(promo_source)
            return chat.id, "joined"
        except UserAlreadyParticipant:
            chat = await acc.get_chat(promo_source)
            return chat.id, "already"
        except InviteRequestSent:
            return None, "requested"

    try:
        chat = await acc.get_chat(promo_source)
        try:
            await acc.join_chat(chat.id)
        except Exception:
            pass
        return chat.id, "ready"
    except Exception:
        return promo_source, "ready"


async def scan_and_request_from_chat(
    message: Message,
    user_id: int,
    promo_source: str,
    limit: int = 30,
):
    my_clients = get_clients_for_user(user_id)
    if not my_clients:
        await message.reply("⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` use karein.")
        return

    acc = my_clients[0]
    status = await message.reply(f"🔍 **Scanning `{promo_source}` for links...**")

    chat_peer, peer_state = await _resolve_promo_peer(acc, promo_source)
    if peer_state == "requested":
        await status.edit("⏳ **Promo channel me join request bhej di gayi hai — approve hone ke baad try karein.**")
        return
    if chat_peer is None:
        await status.edit("❌ **Promo channel resolve nahi ho paya.**")
        return

    collected_links: list[str] = []
    seen_chat_links = processed_links.setdefault(chat_peer, set())

    try:
        async for msg in acc.get_chat_history(chat_peer, limit=limit):
            combined = f"{msg.text or ''}\n{msg.caption or ''}"
            for found in extract_telegram_links(combined):
                if found not in seen_chat_links and found not in collected_links:
                    collected_links.append(found)
    except Exception as e:
        await status.edit(f"❌ **Scan failed:** `{e}`")
        return

    if not collected_links:
        await status.edit("⚠️ **Koi naya Telegram link nahi mila.**")
        return

    await status.edit(f"🔗 **Found `{len(collected_links)}` links.** Request/join start ho raha hai...")

    joined_cnt = 0
    req_cnt = 0
    already_cnt = 0
    failed_cnt = 0

    for idx, link in enumerate(collected_links, 1):
        seen_chat_links.add(link)
        res = await _try_join_or_request(acc, link)
        if res == "joined":
            joined_cnt += 1
        elif res == "requested":
            req_cnt += 1
        elif res == "already":
            already_cnt += 1
        else:
            failed_cnt += 1

        if idx < len(collected_links):
            await asyncio.sleep(random.uniform(3.0, 5.5))
            if idx % 8 == 0:
                await asyncio.sleep(6.0)

    await status.edit(
        "✅ **ᴀᴜᴛᴏ ʀᴇQᴜᴇsᴛ / ᴊᴏɪɴ ᴄᴏᴍᴘʟᴇᴛᴇᴅ!**\n\n"
        f"• **ᴛᴏᴛᴀʟ ʟɪɴᴋs:** `{len(collected_links)}`\n"
        f"• **ʀᴇQᴜᴇsᴛ sᴇɴᴛ:** `{req_cnt}`\n"
        f"• **ᴊᴏɪɴᴇᴅ:** `{joined_cnt}`\n"
        f"• **ᴀʟʀᴇᴀᴅʏ ɪɴ:** `{already_cnt}`\n"
        f"• **ꜰᴀɪʟᴇᴅ:** `{failed_cnt}`"
    )


async def start_live_promo_watch(message: Message, user_id: int, promo_source: str):
    my_clients = get_clients_for_user(user_id)
    if not my_clients:
        await message.reply("⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` use karein.")
        return

    acc = my_clients[0]
    chat_peer, peer_state = await _resolve_promo_peer(acc, promo_source)
    if peer_state == "requested":
        await message.reply("⏳ **Promo channel me join request bhej di gayi hai — approve hone ke baad watch start karein.**")
        return
    if chat_peer is None:
        await message.reply("❌ **Promo channel resolve nahi ho paya.**")
        return

    watched_promo_chats.setdefault(user_id, set()).add(chat_peer)
    processed_links.setdefault(chat_peer, set())

    await message.reply(
        "👁️ **ʟɪᴠᴇ ᴘʀᴏᴍᴏ ᴡᴀᴛᴄʜᴇʀ ᴀᴄᴛɪᴠᴀᴛᴇᴅ!**\n\n"
        f"• **ᴄʜᴀᴛ ɪᴅ:** `{chat_peer}`\n"
        "• Ab jaise hi is channel/group me koi link aayega, automatic join/request jayegi.\n"
        "• Band karne ke liye: `/promostop`"
    )


def register_promo_watcher(app: Client):
    """Attaches live incoming message watcher onto added userbot accounts."""
    global _watcher_registered
    if _watcher_registered:
        return
    _watcher_registered = True

    async def _on_new_promo_message(client: Client, msg: Message):
        chat_id = msg.chat.id if msg.chat else None
        if not chat_id:
            return

        # Check if any user is watching this chat_id
        active_watchers = [
            uid for uid, cset in watched_promo_chats.items() if chat_id in cset
        ]
        if not active_watchers:
            return

        combined = f"{msg.text or ''}\n{msg.caption or ''}"
        links = extract_telegram_links(combined)
        if not links:
            return

        seen_set = processed_links.setdefault(chat_id, set())
        for link in links:
            if link in seen_set:
                continue
            seen_set.add(link)
            await asyncio.sleep(random.uniform(2.5, 4.5))
            for uid in active_watchers:
                for acc in get_clients_for_user(uid):
                    await _try_join_or_request(acc, link)
                    await asyncio.sleep(random.uniform(2.0, 3.5))

    # Attach handler to all currently loaded user clients
    from utils.storage import get_all_clients_flat
    for acc in get_all_clients_flat():
        acc.add_handler(_on_new_promo_message, filters.incoming)
