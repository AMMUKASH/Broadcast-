import asyncio
import os

from pyrogram import Client

import config
from modules.promo_joiner import attach_watcher_to_client
from modules.vc import start_call_client
from utils.storage import (
    access_data,
    clear_user_vc_state,
    get_all_clients_flat,
    get_clients_for_user,
    get_session_string,
    list_all_mongo_sessions,
    register_user_session,
    restore_persisted_vcs_for_user,
    save_session_string,
    unregister_all_user_sessions,
)


async def _extract_session_string(client: Client) -> str | None:
    try:
        if getattr(client, "session_string", None):
            return client.session_string
        if hasattr(client, "export_session_string"):
            return await client.export_session_string()
    except Exception:
        return None
    return None


async def finalize_logged_in_session(
    message, user_id: int, session_name: str, client: Client
):
    sess_str = await _extract_session_string(client)
    if sess_str:
        try:
            save_session_string(user_id, session_name, sess_str)
        except Exception:
            pass
    register_user_session(
        user_id, session_name, client=client, session_string=sess_str
    )
    attach_watcher_to_client(client)
    await start_call_client(user_id, session_name, client)
    config.login_states.pop(user_id, None)
    await message.reply(
        "✅ **ᴀᴄᴄᴏᴜɴᴛ sᴜᴄᴄᴇssꜰᴜʟʟʏ ᴀᴅᴅᴇᴅ & sᴇssɪᴏɴ sᴀᴠᴇᴅ!**\n"
        f"• **sᴇssɪᴏɴ:** `{session_name}`\n"
        f"• **ʏᴏᴜʀ ᴀᴄᴛɪᴠᴇ ᴀᴄᴄᴏᴜɴᴛs:** `{len(get_clients_for_user(user_id))}`"
    )


async def _start_single_client(
    user_id: int,
    session_name: str,
    session_path: str,
    session_string: str | None = None,
):
    if session_string:
        client = Client(
            name=session_name,
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            session_string=session_string,
            workdir=config.SESSION_DIR,
        )
    else:
        client = Client(
            name=session_name,
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            workdir=config.SESSION_DIR,
        )

    try:
        await client.start()
        exported = session_string or await _extract_session_string(client)
        if exported:
            try:
                save_session_string(user_id, session_name, exported)
            except Exception:
                pass
        register_user_session(
            user_id, session_name, client=client, session_string=exported
        )
        attach_watcher_to_client(client)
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

    os.makedirs(config.SESSION_DIR, exist_ok=True)
    tasks = []
    started_keys: set[tuple[int, str]] = set()

    # 1. Pehle MongoDB me saved session strings se start karo (restart/wipe-proof)
    for doc in list_all_mongo_sessions():
        uid = int(doc.get("user_id", config.OWNER_ID))
        sname = doc.get("session_name")
        sstr = doc.get("session_string")
        if sname and sstr and (uid, sname) not in started_keys:
            started_keys.add((uid, sname))
            tasks.append(
                _start_single_client(
                    uid,
                    sname,
                    os.path.join(config.SESSION_DIR, sname),
                    session_string=sstr,
                )
            )

    # 2. access_data me mapped sessions check karo
    sessions_map = access_data.get("user_sessions", {})
    for uid_str, session_list in sessions_map.items():
        uid = int(uid_str)
        for session_name in session_list:
            if (uid, session_name) in started_keys:
                continue
            saved_str = get_session_string(uid, session_name)
            session_file = os.path.join(
                config.SESSION_DIR, f"{session_name}.session"
            )
            if saved_str or os.path.exists(session_file):
                started_keys.add((uid, session_name))
                tasks.append(
                    _start_single_client(
                        uid,
                        session_name,
                        os.path.join(config.SESSION_DIR, session_name),
                        session_string=saved_str,
                    )
                )

    # 3. Local .session files ko bhi start karo
    for filename in sorted(os.listdir(config.SESSION_DIR)):
        if filename.endswith(".session") and filename != "bot_controller.session":
            session_name = filename[:-8]
            if (config.OWNER_ID, session_name) not in started_keys:
                started_keys.add((config.OWNER_ID, session_name))
                register_user_session(config.OWNER_ID, session_name)
                tasks.append(
                    _start_single_client(
                        config.OWNER_ID,
                        session_name,
                        os.path.join(config.SESSION_DIR, session_name),
                    )
                )

    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)

    for uid in list(config.user_clients.keys()):
        restore_persisted_vcs_for_user(uid)


async def reload_all_user_clients(user_id: int | None = None) -> tuple[int, int]:
    """Fast reloads/updates active accounts from saved sessions without re-login.
    If user_id is given, reloads only that user's accounts; else reloads all users.
    Returns (reloaded_count, total_attempted).
    """
    if user_id is not None:
        old_sessions = list(config.user_clients.get(user_id, {}).keys())
        await stop_user_clients(user_id, clear_vc_state=False)

        os.makedirs(config.SESSION_DIR, exist_ok=True)
        tasks = []
        started_names: set[str] = set()

        # 1. MongoDB saved sessions for this user
        for doc in list_all_mongo_sessions():
            if int(doc.get("user_id", -1)) != int(user_id):
                continue
            sname = doc.get("session_name")
            sstr = doc.get("session_string")
            if sname and sstr and sname not in started_names:
                started_names.add(sname)
                tasks.append(
                    _start_single_client(
                        user_id,
                        sname,
                        os.path.join(config.SESSION_DIR, sname),
                        session_string=sstr,
                    )
                )

        # 2. Mapped / local sessions for this user
        mapped = list(access_data.get("user_sessions", {}).get(str(user_id), []))
        for sname in mapped + old_sessions:
            if sname in started_names:
                continue
            saved_str = get_session_string(user_id, sname)
            sfile = os.path.join(config.SESSION_DIR, f"{sname}.session")
            if saved_str or os.path.exists(sfile):
                started_names.add(sname)
                tasks.append(
                    _start_single_client(
                        user_id,
                        sname,
                        os.path.join(config.SESSION_DIR, sname),
                        session_string=saved_str,
                    )
                )

        if not tasks:
            return 0, 0

        results = await asyncio.gather(*tasks, return_exceptions=True)
        ok_count = sum(
            1 for r in results if r is not None and not isinstance(r, Exception)
        )
        restore_persisted_vcs_for_user(user_id)
        return ok_count, len(tasks)

    await stop_all_clients()
    await start_all_user_clients()
    active_total = len(get_all_clients_flat())
    return active_total, active_total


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
        await asyncio.gather(
            *(_stop_single_client(acc) for acc in cmap.values()),
            return_exceptions=True,
        )


async def stop_all_clients():
    all_c = get_all_clients_flat()
    config.user_clients.clear()
    config.user_calls.clear()
    if all_c:
        await asyncio.gather(
            *(_stop_single_client(acc) for acc in all_c),
            return_exceptions=True,
        )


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
    await message.reply(
        "🗑️ **ᴀᴀᴘᴋᴇ sᴀʙʜɪ ᴀᴄᴄᴏᴜɴᴛs ʀᴇᴍᴏᴠᴇ ʜᴏ ɢᴀʏᴇ!**\n"
        f"• **ᴄʟᴇᴀʀᴇᴅ sᴇssɪᴏɴs:** `{count}`"
    )
