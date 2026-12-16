import asyncio
import os

from pyrogram import Client

import config
from modules.vc import start_call_client
from utils.storage import (
    access_data,
    clear_user_vc_state,
    get_all_clients_flat,
    get_clients_for_user,
    register_user_session,
    restore_persisted_vcs_for_user,
    unregister_all_user_sessions,
)


async def finalize_logged_in_session(message, user_id: int, session_name: str, client: Client):
    register_user_session(user_id, session_name, client=client)
    await start_call_client(user_id, session_name, client)
    config.login_states.pop(user_id, None)
    await message.reply(
        "✅ **ᴀᴄᴄᴏᴜɴᴛ sᴜᴄᴄᴇssꜰᴜʟʟʏ ᴀᴅᴅᴇᴅ & sᴇssɪᴏɴ sᴀᴠᴇᴅ!**\n"
        f"• **sᴇssɪᴏɴ:** `{session_name}`\n"
        f"• **ʏᴏᴜʀ ᴀᴄᴛɪᴠᴇ ᴀᴄᴄᴏᴜɴᴛs:** `{len(get_clients_for_user(user_id))}`"
    )


async def _start_single_client(user_id: int, session_name: str, session_path: str):
    client = Client(session_path, api_id=config.API_ID, api_hash=config.API_HASH)
    try:
        await client.start()
        register_user_session(user_id, session_name, client=client)
        await start_call_client(user_id, session_name, client)
        print(f"[+] Loaded session '{session_name}' for user {user_id}")
        return client
    except Exception as e:
        print(f"[-] Failed session {session_name} (user {user_id}): {e}")
        return None


async def start_all_user_clients():
    config.user_clients.clear()
    config.user_calls.clear()
    config.active_vcs.clear()

    if not os.path.exists(config.SESSION_DIR):
        return

    tasks = []
    mapped_sessions = set()
    sessions_map = access_data.get("user_sessions", {})

    for uid_str, session_list in sessions_map.items():
        uid = int(uid_str)
        for session_name in session_list:
            session_file = os.path.join(config.SESSION_DIR, f"{session_name}.session")
            if os.path.exists(session_file):
                mapped_sessions.add(session_name)
                tasks.append(
                    _start_single_client(uid, session_name, os.path.join(config.SESSION_DIR, session_name))
                )

    for filename in sorted(os.listdir(config.SESSION_DIR)):
        if filename.endswith(".session") and filename != "bot_controller.session":
            session_name = filename[:-8]
            if session_name not in mapped_sessions:
                register_user_session(config.OWNER_ID, session_name)
                tasks.append(
                    _start_single_client(
                        config.OWNER_ID, session_name, os.path.join(config.SESSION_DIR, session_name)
                    )
                )

    if tasks:
        await asyncio.gather(*tasks)

    for uid in list(config.user_clients.keys()):
        restore_persisted_vcs_for_user(uid)


async def _stop_single_client(acc: Client):
    try:
        await acc.stop()
    except Exception:
        pass


async def stop_user_clients(user_id: int, clear_vc_state: bool = False):
    if clear_vc_state:
        clear_user_vc_state(user_id)
    config.user_calls.pop(user_id, None)
    cmap = config.user_clients.pop(user_id, {})
    if cmap:
        await asyncio.gather(*(_stop_single_client(acc) for acc in cmap.values()))


async def stop_all_clients():
    all_c = get_all_clients_flat()
    config.user_clients.clear()
    config.user_calls.clear()
    if all_c:
        await asyncio.gather(*(_stop_single_client(acc) for acc in all_c))


async def execute_remove_all(message, user_id: int):
    session_names = list(config.user_clients.get(user_id, {}).keys())
    count = len(session_names)
    await stop_user_clients(user_id, clear_vc_state=True)
    unregister_all_user_sessions(user_id)
    for sname in session_names:
        for ext in (".session", ".session-journal"):
            fpath = os.path.join(config.SESSION_DIR, f"{sname}{ext}")
            if os.path.exists(fpath):
                try:
                    os.remove(fpath)
                except Exception:
                    pass
    await message.reply(f"🗑️ **ᴀᴀᴘᴋᴇ sᴀʙʜɪ ᴀᴄᴄᴏᴜɴᴛs ʀᴇᴍᴏᴠᴇ ʜᴏ ɢᴀʏᴇ!**\n• **ᴄʟᴇᴀʀᴇᴅ sᴇssɪᴏɴs:** `{count}`")
