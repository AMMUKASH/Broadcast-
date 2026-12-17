import asyncio
import random
import time

from pyrogram import Client
from pyrogram.enums import ChatType
from pyrogram.errors import FloodWait

import config
from utils.storage import (
    get_clients_for_user,
    restore_persisted_vcs_for_user,
    sync_persisted_vcs,
)

VC_JOIN_DELAY_MIN = 1.5
VC_JOIN_DELAY_MAX = 2.5
VC_BATCH_PAUSE_EVERY = 10
VC_BATCH_PAUSE_SEC = 4.5
MAX_VC_FLOOD_RETRIES = 3


def _get_vc_collection():
    db = getattr(config, "MONGO_DB", None)
    if db is None:
        return None
    return db["vc_states"]


def _save_vc_state_mongo(user_id: int, entries: list[list]):
    col = _get_vc_collection()
    if col is None:
        return
    try:
        col.update_one(
            {"user_id": int(user_id)},
            {
                "$set": {
                    "user_id": int(user_id),
                    "active_vcs": entries,
                    "updated_at": int(time.time()),
                }
            },
            upsert=True,
        )
    except Exception:
        pass


def _sync_vc_everywhere(user_id: int):
    try:
        sync_persisted_vcs(user_id)
    except Exception:
        pass
    client_map = config.user_clients.get(user_id, {})
    id_to_name = {id(acc): sname for sname, acc in client_map.items()}
    entries = []
    for cid, chat_id in config.active_vcs.get(user_id, set()):
        sname = id_to_name.get(cid)
        if sname:
            entries.append([sname, int(chat_id)])
    _save_vc_state_mongo(user_id, entries)


async def start_call_client(user_id: int, session_name: str, client: Client):
    if config.PyTgCalls is None:
        return None
    try:
        vc = config.PyTgCalls(client)
        await vc.start()
        config.user_calls.setdefault(user_id, {})[session_name] = vc
        return vc
    except Exception as e:
        config.PYTGCALLS_IMPORT_ERROR = str(e)
        print(f"[-] PyTgCalls vc.start() failed for {session_name}: {e}")
        return None


async def get_or_init_call_client(user_id: int, acc: Client):
    cmap = config.user_clients.get(user_id, {})
    call_map = config.user_calls.setdefault(user_id, {})
    for sname, client in cmap.items():
        if id(client) == id(acc):
            vc = call_map.get(sname)
            if vc is not None:
                return vc
            return await start_call_client(user_id, sname, client)
    return None


async def _join_vc_muted_tgcalls(vc, chat_id: int):
    if config.MediaStream is not None and config.AudioQuality is not None:
        stream = config.MediaStream(
            "https://raw.githubusercontent.com/pytgcalls/pytgcalls/master/example/resources/silence.mp3",
            audio_parameters=config.AudioQuality.LOW,
            video_flags=config.MediaStream.Flags.IGNORE,
        )
        if hasattr(vc, "play"):
            await vc.play(chat_id, stream)
        else:
            await vc.join_group_call(chat_id, stream)
    else:
        await vc.join_group_call(chat_id, None)


async def _leave_vc_tgcalls(vc, chat_id: int):
    if hasattr(vc, "leave_call"):
        await vc.leave_call(chat_id)
    else:
        await vc.leave_group_call(chat_id)


async def _join_single_vc_muted(
    user_id: int, acc: Client, chat_id: int
) -> tuple[bool, str | None]:
    cid = id(acc)
    vc = await get_or_init_call_client(user_id, acc)
    if vc is None:
        return False, config.PYTGCALLS_IMPORT_ERROR or "py-tgcalls not available"

    for attempt in range(MAX_VC_FLOOD_RETRIES + 1):
        try:
            await _join_vc_muted_tgcalls(vc, int(chat_id))
            config.active_vcs.setdefault(user_id, set()).add((cid, int(chat_id)))
            _sync_vc_everywhere(user_id)
            return True, None
        except FloodWait as fw:
            if attempt < MAX_VC_FLOOD_RETRIES:
                await asyncio.sleep(min(fw.value + 2, 90))
                continue
            return False, f"FloodWait({fw.value}s)"
        except Exception as e:
            err_msg = str(e)
            if "already" in err_msg.lower() or "joined" in err_msg.lower():
                config.active_vcs.setdefault(user_id, set()).add((cid, int(chat_id)))
                _sync_vc_everywhere(user_id)
                return True, None
            return False, err_msg

    return False, "Unknown VC join error"


async def _vc_join_for_account(user_id: int, acc: Client):
    group_chat_ids = []
    seen = set()
    group_types = {ChatType.GROUP, ChatType.SUPERGROUP}
    try:
        async for dialog in acc.get_dialogs():
            if dialog.chat.type in group_types:
                cid = int(dialog.chat.id)
                if cid not in seen:
                    seen.add(cid)
                    group_chat_ids.append(cid)
    except Exception as e:
        return 0, 0, 0, [f"Dialog fetch error: {e}"]

    joined = 0
    errors = []
    for idx, chat_id in enumerate(group_chat_ids, 1):
        try:
            ok, err = await _join_single_vc_muted(user_id, acc, chat_id)
            if ok:
                joined += 1
            elif err and err not in errors:
                errors.append(err)
        except Exception as e:
            err_msg = str(e)
            if err_msg not in errors:
                errors.append(err_msg)

        if idx < len(group_chat_ids):
            await asyncio.sleep(random.uniform(VC_JOIN_DELAY_MIN, VC_JOIN_DELAY_MAX))
            if idx % VC_BATCH_PAUSE_EVERY == 0:
                await asyncio.sleep(VC_BATCH_PAUSE_SEC)

    return len(group_chat_ids), joined, len(group_chat_ids) - joined, errors


async def execute_vc_join_all(message, uid: int):
    my_clients = get_clients_for_user(uid)
    if not my_clients:
        await message.reply(
            "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` se apni ID add karein."
        )
        return

    status_msg = await message.reply(
        "🎙️ **ᴀᴀᴘᴋᴇ ᴀᴄᴄᴏᴜɴᴛs ᴋᴇ ɢʀᴏᴜᴘs ᴍᴇɪɴ ᴍᴜᴛᴇ ᴠᴄ ᴊᴏɪɴ ʜᴏ ʀᴀʜᴀ ʜᴀɪ...**\n"
        "_Crash-proof retry mode active._"
    )
    raw_results = await asyncio.gather(
        *[_vc_join_for_account(uid, acc) for acc in my_clients],
        return_exceptions=True,
    )

    results = []
    for res in raw_results:
        if isinstance(res, Exception):
            results.append((0, 0, 0, [str(res)]))
        else:
            results.append(res)

    total_groups = sum(r[0] for r in results)
    total_joined = sum(r[1] for r in results)
    total_failed = sum(r[2] for r in results)
    sample_errors = [err for r in results for err in r[3]][:3]
    err_note = (
        f"\n\n⚠️ **Sample Reason:** `{' | '.join(sample_errors)}`"
        if sample_errors
        else ""
    )

    try:
        await status_msg.edit(
            "✅ **ᴠᴄ ᴊᴏɪɴ ᴀʟʟ ᴄᴏᴍᴘʟᴇᴛᴇᴅ (ᴍᴜᴛᴇᴅ)!**\n\n"
            f"• **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{len(my_clients)}`\n"
            f"• **ᴛᴏᴛᴀʟ ɢʀᴏᴜᴘs:** `{total_groups}`\n"
            f"• **ᴠᴄ ᴊᴏɪɴᴇᴅ (ᴍᴜᴛᴇ):** `{total_joined}`\n"
            f"• **ꜰᴀɪʟᴇᴅ / ɴᴏ ᴀᴄᴛɪᴠᴇ ᴠᴄ:** `{total_failed}`{err_note}"
        )
    except Exception:
        pass


async def execute_vc_left_all(message, uid: int):
    my_clients = get_clients_for_user(uid)
    if not my_clients:
        await message.reply("⚠️ **Aapka koi active account nahi hai!**")
        return

    try:
        restore_persisted_vcs_for_user(uid)
    except Exception:
        pass

    status_msg = await message.reply(
        "🔇 **ᴀᴀᴘᴋᴇ ᴀᴄᴄᴏᴜɴᴛs ᴋɪ ᴠᴄ ʟᴇᴀᴠᴇ ʜᴏ ʀᴀʜɪ ʜᴀɪ...**"
    )
    total_left = 0

    for acc in my_clients:
        cid = id(acc)
        for acc_id, chat_id in list(config.active_vcs.get(uid, set())):
            if acc_id == cid:
                try:
                    vc = await get_or_init_call_client(uid, acc)
                    if vc:
                        await _leave_vc_tgcalls(vc, chat_id)
                    total_left += 1
                except Exception:
                    pass
                config.active_vcs.get(uid, set()).discard((cid, chat_id))

    _sync_vc_everywhere(uid)
    try:
        await status_msg.edit(
            f"✅ **ᴠᴄ ʟᴇꜰᴛ ᴀʟʟ ᴄᴏᴍᴘʟᴇᴛᴇᴅ!**\n• **ᴠᴄ ʟᴇꜰᴛ:** `{total_left}`"
        )
    except Exception:
        pass
