import json
import os

import config


def load_access_data() -> dict:
    os.makedirs(config.SESSION_DIR, exist_ok=True)
    if not os.path.exists(config.DATA_FILE):
        return {"sudo_users": [], "user_sessions": {}, "persisted_vcs": {}}
    try:
        with open(config.DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("sudo_users", [])
            data.setdefault("user_sessions", {})
            data.setdefault("persisted_vcs", {})
            return data
    except Exception:
        return {"sudo_users": [], "user_sessions": {}, "persisted_vcs": {}}


def save_access_data(data: dict):
    os.makedirs(config.SESSION_DIR, exist_ok=True)
    with open(config.DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


access_data = load_access_data()


def get_sudo_users() -> set[int]:
    return {int(uid) for uid in access_data.get("sudo_users", [])}


def is_authorized(user_id: int) -> bool:
    return user_id == config.OWNER_ID or user_id in get_sudo_users()


def get_clients_for_user(user_id: int) -> list:
    return list(config.user_clients.get(user_id, {}).values())


def get_all_clients_flat() -> list:
    all_c = []
    for cmap in config.user_clients.values():
        all_c.extend(cmap.values())
    return all_c


def register_user_session(user_id: int, session_name: str, client=None):
    uid_str = str(user_id)
    user_list = access_data.setdefault("user_sessions", {}).setdefault(uid_str, [])
    if session_name not in user_list:
        user_list.append(session_name)
    if client is not None:
        config.user_clients.setdefault(user_id, {})[session_name] = client
    save_access_data(access_data)


def unregister_all_user_sessions(user_id: int):
    uid_str = str(user_id)
    sessions_map = access_data.setdefault("user_sessions", {})
    if uid_str in sessions_map:
        sessions_map[uid_str] = []
    access_data.setdefault("persisted_vcs", {}).pop(uid_str, None)
    save_access_data(access_data)


def clear_user_vc_state(user_id: int):
    config.active_vcs.pop(user_id, None)
    access_data.setdefault("persisted_vcs", {}).pop(str(user_id), None)
    save_access_data(access_data)


def sync_persisted_vcs(user_id: int):
    uid_str = str(user_id)
    client_map = config.user_clients.get(user_id, {})
    id_to_name = {id(acc): sname for sname, acc in client_map.items()}
    entries = []
    for cid, chat_id in config.active_vcs.get(user_id, set()):
        sname = id_to_name.get(cid)
        if sname:
            entries.append([sname, chat_id])
    access_data.setdefault("persisted_vcs", {})[uid_str] = entries
    save_access_data(access_data)


def restore_persisted_vcs_for_user(user_id: int):
    uid_str = str(user_id)
    saved = access_data.get("persisted_vcs", {}).get(uid_str, [])
    client_map = config.user_clients.get(user_id, {})
    restored = set()
    for item in saved:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            sname, chat_id = item[0], int(item[1])
            acc = client_map.get(sname)
            if acc:
                restored.add((id(acc), chat_id))
    if restored:
        config.active_vcs[user_id] = restored
