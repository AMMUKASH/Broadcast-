import asyncio
import random
import re
import time

from pyrogram import Client, filters
from pyrogram.errors import FloodWait, InviteRequestSent, UserAlreadyParticipant
from pyrogram.handlers import MessageHandler
from pyrogram.types import Message

import config
from utils.storage import (
    get_all_clients_flat,
    get_clients_for_user,
    sync_persisted_vcs,
)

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
# track attached client ids to avoid duplicate handlers
_attached_client_ids: set[int] = set()


def _get_promo_collection():
    db = getattr(config, "MONGO_DB", None)
    if db is None:
        return None
    return db["promo_links"]


def _save_links_to_mongo(user_id: int, links: list[str]):
    col = _get_promo_collection()
    if col is None or not links:
        return
    try:
        col.update_one(
            {"user_id": int(user_id)},
            {
                "$addToSet": {"links": {"$each": links}},
                "$set": {"updated_at": int(time.time())},
            },
            upsert=True,
        )
    except Exception:
        pass


def _load_links_from_mongo(user_id: int) -> list[str]:
    col = _get_promo_collection()
    if col is None:
        return []
    try:
        doc = col.find_one({"user_id": int(user_id)})
        if doc and isinstance(doc.get("links"), list):
            return [str(x) for x in doc["links"] if x]
    except Exception:
        pass
    return []


def extract_telegram_links(text: str) -> list[str]:
    if not text:
        return []
    invites = INVITE_PATTERN.findall(text)
    publics = PUBLIC_LINK_PATTERN.findall(text)
    seen: list[str] = []
    for raw in invites + publics:
        clean = raw.strip().rstrip(").,]>\"'")
        if not clean.startswith("http"):
            clean = "https://" + clean
        if clean not in seen:
            seen.append(clean)
    return seen


async def _try_join_vc_for_link(
    acc: Client, user_id: int, link: str, resolved_chat_id=None
) -> bool:
    """Attempts to join the voice chat of the target chat/channel if PyTgCalls is available."""
    if config.PyTgCalls is None or config.MediaStream is None:
        return False

    call_entry = config.user_calls.get(user_id, {}).get(id(acc))
    call_client = None
    if isinstance(call_entry, dict):
        call_client = call_entry.get("client") or call_entry.get("call")
    elif call_entry is not None:
        call_client = call_entry

    if call_client is None:
        return False

    target_chat = resolved_chat_id
    if target_chat is None:
        try:
            chat_obj = await acc.get_chat(link)
            target_chat = getattr(chat_obj, "id", None)
        except Exception:
            return False

    if target_chat is None:
        return False

    try:
        stream = config.MediaStream(
            media_path=None,
            audio_parameters=config.AudioQuality.HIGH if config.AudioQuality else None,
        )
        await call_client.join_call(int(target_chat), stream)
        config.active_vcs.setdefault(user_id, set()).add((id(acc), int(target_chat)))
        sync_persisted_vcs(user_id)
        return True
    except TypeError:
        try:
            await call_client.join_group_call(int(target_chat))
            config.active_vcs.setdefault(user_id, set()).add((id(acc), int(target_chat)))
            sync_persisted_vcs(user_id)
            return True
        except Exception:
            return False
    except Exception:
        return False


async def _try_join_or_request(
    acc: Client, link: str, user_id: int | None = None, join_vc: bool = True
) -> tuple[str, bool]:
    """Returns (status, vc_joined) where status is 'joined', 'requested', 'already', or 'failed'."""
    status = "failed"
    resolved_chat_id = None

    for attempt in range(2):
        try:
            chat = await acc.join_chat(link)
            resolved_chat_id = getattr(chat, "id", None)
            status = "joined"
            break
        except InviteRequestSent:
            status = "requested"
            break
        except UserAlreadyParticipant:
            try:
                chat = await acc.get_chat(link)
                resolved_chat_id = getattr(chat, "id", None)
            except Exception:
                pass
            status = "already"
            break
        except FloodWait as fw:
            if attempt == 0:
                await asyncio.sleep(min(fw.value + 1, 30))
            else:
                status = "failed"
        except Exception:
            status = "failed"
            break

    vc_joined = False
    if join_vc and user_id is not None and status in {"joined", "already"}:
        vc_joined = await _try_join_vc_for_link(acc, user_id, link, resolved_chat_id)

    return status, vc_joined


async def _resolve_promo_peer(acc: Client, promo_source: str):
    """Joins promo channel if needed and returns (chat_peer, status)."""
    if "t.me/+" in promo_source or "joinchat/" in promo_source:
        try:
            chat = await acc.join_chat(promo_source)
            return chat.id, "joined"
        except UserAlreadyParticipant:
            chat = await acc.get_chat(promo_source)
            return chat.id, "already"
        except InviteRequestSent:
            return None, "requested"
        except Exception:
            return promo_source, "ready"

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
        await message.reply(
            "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` use karein."
        )
        return

    acc = my_clients[0]
    status = await message.reply(f"🔍 **Scanning `{promo_source}` for old + new links...**")

    chat_peer, peer_state = await _resolve_promo_peer(acc, promo_source)
    if peer_state == "requested":
        await status.edit(
            "⏳ **Promo channel me join request bhej di gayi hai — approve hone ke baad try karein.**"
        )
        return
    if chat_peer is None:
        await status.edit("❌ **Promo channel resolve nahi ho paya.**")
        return

    collected_links: list[str] = []
    seen_chat_links = processed_links.setdefault(chat_peer, set())

    for old_link in _load_links_from_mongo(user_id):
        if old_link not in collected_links:
            collected_links.append(old_link)

    try:
        async for msg in acc.get_chat_history(chat_peer, limit=limit):
            combined = f"{msg.text or ''}\n{msg.caption or ''}"
            for found in extract_telegram_links(combined):
                if found not in collected_links:
                    collected_links.append(found)
    except Exception as e:
        await status.edit(f"❌ **Scan failed:** `{e}`")
        return

    if not collected_links:
        await status.edit("⚠️ **Koi Telegram link nahi mila.**")
        return

    _save_links_to_mongo(user_id, collected_links)

    await status.edit(
        f"🔗 **Found `{len(collected_links)}` links (Old + New).** "
        f"Request/join + VC across `{len(my_clients)}` account(s) start ho raha hai..."
    )

    joined_cnt = 0
    req_cnt = 0
    already_cnt = 0
    failed_cnt = 0
    vc_cnt = 0

    for idx, link in enumerate(collected_links, 1):
        seen_chat_links.add(link)
        for client_acc in my_clients:
            res, vc_ok = await _try_join_or_request(
                client_acc, link, user_id=user_id, join_vc=True
            )
            if vc_ok:
                vc_cnt += 1
            if res == "joined":
                joined_cnt += 1
            elif res == "requested":
                req_cnt += 1
            elif res == "already":
                already_cnt += 1
            else:
                failed_cnt += 1
            await asyncio.sleep(random.uniform(1.5, 3.0))

        if idx < len(collected_links):
            await asyncio.sleep(random.uniform(3.0, 5.5))
            if idx % 8 == 0:
                await asyncio.sleep(6.0)

    await status.edit(
        "✅ **ᴀᴜᴛᴏ ʀᴇQᴜᴇsᴛ / ᴊᴏɪɴ + ᴠᴄ ᴄᴏᴍᴘʟᴇᴛᴇᴅ!**\n\n"
        f"• **ᴛᴏᴛᴀʟ ʟɪɴᴋs:** `{len(collected_links)}`\n"
        f"• **ᴀᴄᴄᴏᴜɴᴛs:** `{len(my_clients)}`\n"
        f"• **ʀᴇQᴜᴇsᴛ sᴇɴᴛ:** `{req_cnt}`\n"
        f"• **ᴊᴏɪɴᴇᴅ:** `{joined_cnt}`\n"
        f"• **ᴀʟʀᴇᴀᴅʏ ɪɴ:** `{already_cnt}`\n"
        f"• **ᴠᴄ ᴊᴏɪɴᴇᴅ:** `{vc_cnt}`\n"
        f"• **ꜰᴀɪʟᴇᴅ:** `{failed_cnt}`"
    )


async def start_live_promo_watch(message: Message, user_id: int, promo_source: str):
    my_clients = get_clients_for_user(user_id)
    if not my_clients:
        await message.reply(
            "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` use karein."
        )
        return

    acc = my_clients[0]
    chat_peer, peer_state = await _resolve_promo_peer(acc, promo_source)
    if peer_state == "requested":
        await message.reply(
            "⏳ **Promo channel me join request bhej di gayi hai — approve hone ke baad watch start karein.**"
        )
        return
    if chat_peer is None:
        await message.reply("❌ **Promo channel resolve nahi ho paya.**")
        return

    watched_promo_chats.setdefault(user_id, set()).add(chat_peer)
    seen_set = processed_links.setdefault(chat_peer, set())

    backlog_links = _load_links_from_mongo(user_id)
    try:
        async for msg in acc.get_chat_history(chat_peer, limit=30):
            combined = f"{msg.text or ''}\n{msg.caption or ''}"
            for found in extract_telegram_links(combined):
                if found not in backlog_links:
                    backlog_links.append(found)
    except Exception:
        pass

    if backlog_links:
        _save_links_to_mongo(user_id, backlog_links)
        for link in backlog_links:
            seen_set.add(link)
            for client_acc in my_clients:
                await _try_join_or_request(
                    client_acc, link, user_id=user_id, join_vc=True
                )
                await asyncio.sleep(random.uniform(1.5, 2.5))

    await message.reply(
        "👁️ **ʟɪᴠᴇ ᴘʀᴏᴍᴏ ᴡᴀᴛᴄʜᴇʀ ᴀᴄᴛɪᴠᴀᴛᴇᴅ!**\n\n"
        f"• **ᴄʜᴀᴛ ɪᴅ:** `{chat_peer}`\n"
        f"• **ᴏʟᴅ ʟɪɴᴋs ᴘʀᴏᴄᴇssᴇᴅ:** `{len(backlog_links)}`\n"
        "• Ab jaise hi is channel/group me naya link aayega, automatic join/request + VC jayegi.\n"
        "• Band karne ke liye: `/promostop`"
    )


def attach_watcher_to_client(client: Client):
    """Attaches live incoming message watcher onto a single userbot client."""
    cid = id(client)
    if cid in _attached_client_ids:
        return
    _attached_client_ids.add(cid)

    async def _on_new_promo_message(c: Client, msg: Message):
        chat_id = msg.chat.id if msg.chat else None
        if not chat_id:
            return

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
                _save_links_to_mongo(uid, [link])
                for acc in get_clients_for_user(uid):
                    await _try_join_or_request(acc, link, user_id=uid, join_vc=True)
                    await asyncio.sleep(random.uniform(2.0, 3.5))

    client.add_handler(MessageHandler(_on_new_promo_message, filters.incoming), group=0)


def register_promo_watcher(app=None):
    """Attaches live incoming message watcher onto all currently loaded userbot clients."""
    for acc in get_all_clients_flat():
        attach_watcher_to_client(acc)
