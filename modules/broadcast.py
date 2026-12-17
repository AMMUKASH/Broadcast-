import asyncio
import os
import random
import tempfile
import time

from pyrogram import Client
from pyrogram.enums import ChatType
from pyrogram.errors import (
    ChatWriteForbidden,
    FloodWait,
    InputUserDeactivated,
    PeerFlood,
    PeerIdInvalid,
    UserIsBlocked,
)
from pyrogram.types import Message

import config
from utils.storage import get_clients_for_user

# Safe pacing taaki Telegram account restrict/limit na kare
MAX_CONCURRENCY_PER_ACCOUNT = int(os.getenv("BROADCAST_CONCURRENCY", "2"))
MAX_PM_CONCURRENCY_PER_ACCOUNT = int(os.getenv("BROADCAST_PM_CONCURRENCY", "1"))

MIN_DELAY = float(os.getenv("BROADCAST_MIN_DELAY", "0.6"))
MAX_DELAY = float(os.getenv("BROADCAST_MAX_DELAY", "1.4"))

PM_MIN_DELAY = float(os.getenv("BROADCAST_PM_MIN_DELAY", "1.2"))
PM_MAX_DELAY = float(os.getenv("BROADCAST_PM_MAX_DELAY", "2.5"))

MAX_FLOOD_WAIT_RETRIES = 3


def _get_mongo_collections():
    db = getattr(config, "MONGO_DB", None)
    if db is None:
        return None, None
    return db["broadcast_logs"], db["broadcast_targets"]


def _save_mongo_targets(
    user_id: int, session_name: str, target_mode: str, chat_ids: list[int]
):
    _, targets_col = _get_mongo_collections()
    if targets_col is None:
        return
    try:
        targets_col.update_one(
            {
                "user_id": int(user_id),
                "session_name": session_name,
                "target_mode": target_mode,
            },
            {
                "$set": {
                    "user_id": int(user_id),
                    "session_name": session_name,
                    "target_mode": target_mode,
                    "chat_ids": chat_ids,
                    "updated_at": int(time.time()),
                }
            },
            upsert=True,
        )
    except Exception:
        pass


def _save_mongo_broadcast_log(
    user_id: int,
    target_mode: str,
    sent: int,
    failed: int,
    skipped: int,
    duration_sec: float,
    last_error: str | None = None,
    fail_reasons: dict[str, int] | None = None,
):
    logs_col, _ = _get_mongo_collections()
    if logs_col is None:
        return
    try:
        logs_col.insert_one(
            {
                "user_id": int(user_id),
                "target_mode": target_mode,
                "sent": int(sent),
                "failed": int(failed),
                "skipped": int(skipped),
                "duration_sec": round(duration_sec, 2),
                "last_error": last_error,
                "fail_reasons": fail_reasons or {},
                "timestamp": int(time.time()),
            }
        )
    except Exception:
        pass


def _has_media(target_msg: Message) -> bool:
    return bool(
        target_msg.photo
        or target_msg.video
        or target_msg.animation
        or target_msg.document
        or target_msg.audio
        or target_msg.voice
        or target_msg.sticker
    )


async def _send_payload_to_chat(
    acc: Client,
    chat_id: int,
    target_msg: Message,
    media_path: str | None,
):
    text_content = target_msg.text or target_msg.caption
    caption = target_msg.caption
    entities = target_msg.entities
    caption_entities = target_msg.caption_entities

    if media_path and os.path.exists(media_path):
        try:
            if target_msg.photo:
                return await acc.send_photo(
                    chat_id,
                    media_path,
                    caption=caption,
                    caption_entities=caption_entities,
                )
            if target_msg.video:
                return await acc.send_video(
                    chat_id,
                    media_path,
                    caption=caption,
                    caption_entities=caption_entities,
                )
            if target_msg.animation:
                return await acc.send_animation(
                    chat_id,
                    media_path,
                    caption=caption,
                    caption_entities=caption_entities,
                )
            if target_msg.document:
                return await acc.send_document(
                    chat_id,
                    media_path,
                    caption=caption,
                    caption_entities=caption_entities,
                )
            if target_msg.audio:
                return await acc.send_audio(
                    chat_id,
                    media_path,
                    caption=caption,
                    caption_entities=caption_entities,
                )
            if target_msg.voice:
                return await acc.send_voice(
                    chat_id,
                    media_path,
                    caption=caption,
                    caption_entities=caption_entities,
                )
            if target_msg.sticker:
                return await acc.send_sticker(chat_id, media_path)
        except Exception:
            if text_content:
                return await acc.send_message(chat_id, text_content)
            raise

    if text_content:
        return await acc.send_message(chat_id, text_content, entities=entities)

    raise ValueError("Unsupported message type for broadcast")


async def _collect_targets_for_account(
    acc: Client, user_id: int, target_mode: str, allowed_types: set[ChatType]
) -> list[int]:
    targets: list[int] = []
    seen: set[int] = set()
    try:
        async for dialog in acc.get_dialogs():
            chat = dialog.chat
            if chat.type not in allowed_types:
                continue

            if chat.type == ChatType.PRIVATE:
                if getattr(chat, "is_self", False):
                    continue
                if getattr(chat, "is_deleted", False):
                    continue
                if getattr(chat, "is_bot", False):
                    continue

            cid = int(chat.id)
            if cid not in seen:
                seen.add(cid)
                targets.append(cid)
    except Exception as e:
        raise RuntimeError(f"Dialogs error: {e}") from e

    sname = getattr(acc, "name", str(id(acc)))
    _save_mongo_targets(user_id, sname, target_mode, targets)
    return targets


def _classify_error(exc: Exception) -> str:
    if isinstance(exc, UserIsBlocked):
        return "blocked"
    if isinstance(exc, InputUserDeactivated):
        return "deleted_user"
    if isinstance(exc, PeerIdInvalid):
        return "invalid_peer"
    if isinstance(exc, ChatWriteForbidden):
        return "no_write_perm"
    if isinstance(exc, PeerFlood):
        return "peer_flood_limit"
    if isinstance(exc, FloodWait):
        return "flood_wait"
    return type(exc).__name__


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

    start_ts = time.monotonic()
    status = await message.reply(
        f"🚀 **ʙʀᴏᴀᴅᴄᴀsᴛ ({target_mode.upper()}) sᴛᴀʀᴛᴇᴅ...**\n"
        "_Safe retry mode enabled taaki bot crash na ho._"
    )

    if target_mode == "groups":
        allowed_types = {ChatType.GROUP, ChatType.SUPERGROUP}
    elif target_mode == "pm":
        allowed_types = {ChatType.PRIVATE}
    else:
        allowed_types = {ChatType.GROUP, ChatType.SUPERGROUP, ChatType.PRIVATE}

    is_pm_only = target_mode == "pm"
    concurrency = (
        MAX_PM_CONCURRENCY_PER_ACCOUNT
        if is_pm_only
        else MAX_CONCURRENCY_PER_ACCOUNT
    )
    min_d = PM_MIN_DELAY if is_pm_only else MIN_DELAY
    max_d = PM_MAX_DELAY if is_pm_only else MAX_DELAY

    shared_media_path: str | None = None
    if _has_media(target_msg):
        try:
            shared_media_path = await bot_client.download_media(
                target_msg,
                file_name=os.path.join(tempfile.gettempdir(), ""),
            )
        except Exception:
            shared_media_path = None

    lock = asyncio.Lock()
    state = {
        "sent": 0,
        "failed": 0,
        "skipped": 0,
        "last_error": None,
        "reasons": {},
    }

    async def _record_success():
        async with lock:
            state["sent"] += 1

    async def _record_skipped(reason: str):
        async with lock:
            state["skipped"] += 1
            state["reasons"][reason] = state["reasons"].get(reason, 0) + 1

    async def _record_failure(exc: Exception):
        reason = _classify_error(exc)
        async with lock:
            state["failed"] += 1
            state["last_error"] = f"{reason}: {exc}"
            state["reasons"][reason] = state["reasons"].get(reason, 0) + 1

    async def _send_one(
        acc: Client,
        chat_id: int,
        sem: asyncio.Semaphore,
        stop_account: asyncio.Event,
    ):
        if stop_account.is_set():
            await _record_skipped("account_limit_paused")
            return

        async with sem:
            for attempt in range(MAX_FLOOD_WAIT_RETRIES + 1):
                if stop_account.is_set():
                    await _record_skipped("account_limit_paused")
                    return
                try:
                    await _send_payload_to_chat(
                        acc, chat_id, target_msg, shared_media_path
                    )
                    await _record_success()
                    await asyncio.sleep(random.uniform(min_d, max_d))
                    return
                except (UserIsBlocked, InputUserDeactivated, PeerIdInvalid) as e:
                    await _record_skipped(_classify_error(e))
                    return
                except ChatWriteForbidden as e:
                    await _record_skipped(_classify_error(e))
                    return
                except PeerFlood:
                    # Is account par DM/spam limit aa gayi hai; is account ko pause karo
                    stop_account.set()
                    await _record_skipped("peer_flood_limit")
                    return
                except FloodWait as fw:
                    if attempt < MAX_FLOOD_WAIT_RETRIES:
                        await asyncio.sleep(min(fw.value + 2, 120))
                        continue
                    await _record_failure(fw)
                    return
                except Exception as e:
                    await _record_failure(e)
                    return

    async def _run_for_account(acc: Client):
        stop_account = asyncio.Event()
        try:
            targets = await _collect_targets_for_account(
                acc, user_id, target_mode, allowed_types
            )
        except Exception as e:
            await _record_failure(e)
            return

        sem = asyncio.Semaphore(concurrency)
        await asyncio.gather(
            *(_send_one(acc, cid, sem, stop_account) for cid in targets),
            return_exceptions=True,
        )

    try:
        await asyncio.gather(
            *(_run_for_account(acc) for acc in my_clients),
            return_exceptions=True,
        )
    finally:
        if shared_media_path and os.path.exists(shared_media_path):
            try:
                os.remove(shared_media_path)
            except Exception:
                pass

    elapsed = time.monotonic() - start_ts
    sent = state["sent"]
    failed = state["failed"]
    skipped = state["skipped"]
    last_error = state["last_error"]
    reasons = state["reasons"]

    _save_mongo_broadcast_log(
        user_id, target_mode, sent, failed, skipped, elapsed, last_error, reasons
    )

    reasons_line = ""
    if reasons:
        top = ", ".join(
            f"{k}:{v}"
            for k, v in sorted(reasons.items(), key=lambda item: -item[1])[:5]
        )
        reasons_line = f"\n• **ᴅᴇᴛᴀɪʟs:** `{top}`"

    err_line = (
        f"\n• **ʟᴀsᴛ ᴇʀʀᴏʀ:** `{last_error}`" if last_error and sent == 0 else ""
    )
    try:
        await status.edit(
            f"✅ **ʙʀᴏᴀᴅᴄᴀsᴛ ({target_mode.upper()}) ᴅᴏɴᴇ!**\n"
            f"• **sᴇɴᴛ:** `{sent}`\n"
            f"• **sᴋɪᴘᴘᴇᴅ (dead/blocked/limit):** `{skipped}`\n"
            f"• **ꜰᴀɪʟᴇᴅ:** `{failed}`\n"
            f"• **ᴛɪᴍᴇ:** `{elapsed:.1f}s`{reasons_line}{err_line}"
        )
    except Exception:
        pass
