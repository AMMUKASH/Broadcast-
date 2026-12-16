import json
import os
from typing import Any

import config


def _get_collections():
    db = getattr(config, "MONGO_DB", None)
    if db is None:
        return None, None
    return db["access_data"], db["session_strings"]


def _mongo_load_access_data() -> dict | None:
    col, _ = _get_collections()
    if col is None:
        return None
    try:
        doc = col.find_one({"_id": "global_access"})
        if not doc:
            return None
        return {
            "sudo_users": doc.get("sudo_users", []),
            "user_sessions": doc.get("user_sessions", {}),
            "persisted_vcs": doc.get("persisted_vcs", {}),
        }
    except Exception as e:
        print(f"[!] Mongo load access_data warning: {e}")
        return None


def _mongo_save_access_data(data: dict) -> bool:
    col, _ = _get_collections()
    if col is None:
        return False
    try:
        col.update_one(
            {"_id": "global_access"},
            {
                "$set": {
                    "sudo_users": data.get("sudo_users", []),
                    "user_sessions": data.get("user_sessions", {}),
                    "persisted_vcs": data.get("persisted_vcs", {}),
                }
            },
            upsert=True,
        )
        return True
    except Exception as e:
        print(f"[!] Mongo save access_data warning: {e}")
        return False


def save_session_string(user_id: int, session_name: str, session_string: str):
    if not session_string:
        return
    _, sess_col = _get_collections()
    if sess_col is None:
        return
    try:
        sess_col.update_one(
            {"user_id": int(user_id), "session_name": session_name},
            {
                "$set": {
                    "user_id": int(user_id),
                    "session_name": session_name,
                    "session_string": session_string,
                }
            },
            upsert=True,
        )
    except Exception as e:
        print(f"[!] Mongo save_session_string warning ({session_name}): {e}")


def get_session_string(user_id: int, session_name: str) -> str | None:
    _, sess_col = _get_collections()
    if sess_col is None:
        return None
    try:
        doc = sess_col.find_one({"user_id": int(user_id), "session_name": session_name})
        return doc.get("session_string") if doc else None
    except Exception as e:
        print(f"[!] Mongo get_session_string warning ({session_name}): {e}")
        return None


def list_all_mongo_sessions() -> list[dict[str, Any]]:
    _, sess_col = _get_collections()
    if sess_col is None:
        return []
    try:
        return list(sess_col.find({}, {"_id": 0}))
    except Exception as e:
        print(f"[!] Mongo list_all_mongo_sessions warning: {e}")
        return []


def delete_user_mongo_sessions(user_id: int):
    _, sess_col = _get_collections()
    if sess_col is None:
        return
    try:
        sess_col.delete_many({"user_id": int(user_id)})
    except Exception as e:
        print(f"[!] Mongo delete_user_mongo_sessions warning: {e}")


def load_access_data() -> dict:
    os.makedirs(config.SESSION_DIR, exist_ok=True)
    default_data = {"sudo_users": [], "user_sessions": {}, "persisted_vcs": {}}

    mongo_data = _mongo_load_access_data()
    if mongo_data is not None:
        mongo_data.setdefault("sudo_users", [])
        mongo_data.setdefault("user_sessions", {})
        mongo_data.setdefault("persisted_vcs", {})
        return mongo_data

    if not os.path.exists(config.DATA_FILE):
        return default_data
    try:
        with open(config.DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("sudo_users", [])
            data.setdefault("user_sessions", {})
            data.setdefault("persisted_vcs", {})
            _mongo_save_access_data(data)
            return data
    except Exception:
        return default_data


def save_access_data(data: dict):
    os.makedirs(config.SESSION_DIR, exist_ok=True)
    _mongo_save_access_data(data)
    try:
        with open(config.DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"[!] Local JSON backup save warning: {e}")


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


def register_user_session(
    user_id: int, session_name: str, client=None, session_string: str | None = None
):
    uid_str = str(user_id)
    user_list = access_data.setdefault("user_sessions", {}).setdefault(uid_str, [])
    if session_name not in user_list:
        user_list.append(session_name)
    if client is not None:
        config.user_clients.setdefault(user_id, {})[session_name] = client
    if session_string:
        save_session_string(user_id, session_name, session_string)
    save_access_data(access_data)


def unregister_all_user_sessions(user_id: int):
    uid_str = str(user_id)
    sessions_map = access_data.setdefault("user_sessions", {})
    if uid_str in sessions_map:
        sessions_map[uid_str] = []
    access_data.setdefault("persisted_vcs", {}).pop(uid_str, None)
    delete_user_mongo_sessions(user_id)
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
