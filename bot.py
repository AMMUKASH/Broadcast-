import asyncio
import json
import os
import struct
import sys
import threading
import wave

# Python 3.14+ MainThread event loop fix (Pyrogram import hone se PEHLE hona zaroori hai)
try:
  _main_loop = asyncio.get_event_loop()
  if _main_loop.is_closed():
    raise RuntimeError("Loop closed")
except RuntimeError:
  _main_loop = asyncio.new_event_loop()
  asyncio.set_event_loop(_main_loop)

from pyrogram import Client, filters
import pyrogram.errors
from pyrogram.enums import ChatType
from pyrogram.errors import FloodWait, SessionPasswordNeeded
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import API_HASH, API_ID, BOT_TOKEN, OWNER_ID, SESSION_DIR, START_IMG
from keep_alive import run_flask


def ensure_pytgcalls_errors_patch():
  """pyrogram.errors mein py-tgcalls ke missing error classes dynamically inject karta hai."""
  base_err = getattr(pyrogram.errors, "RPCError", Exception)
  common_names = (
      "GroupcallForbidden",
      "GroupcallInvalid",
      "GroupcallAlreadyJoined",
      "GroupcallNotJoined",
      "GroupcallJoinMissing",
      "GroupcallSsrcInvalid",
      "GroupcallParticipantsTooMuch",
      "GroupcallVideoJoinMissing",
      "CallAlreadyAccepted",
      "CallAlreadyDeclined",
      "CallBusy",
      "CallConnectionFailed",
      "CallNotFound",
      "CallProtocolNotSupported",
      "PhoneCallForbidden",
      "PhoneCallInvalid",
  )
  for err_name in common_names:
    if not hasattr(pyrogram.errors, err_name):
      setattr(pyrogram.errors, err_name, type(err_name, (base_err,), {}))

  err_mod = pyrogram.errors
  orig_getattr = getattr(err_mod, "__getattr__", None)

  def _dynamic_getattr(name: str):
    if hasattr(err_mod, name):
      return getattr(err_mod, name)
    if callable(orig_getattr):
      try:
        return orig_getattr(name)
      except AttributeError:
        pass
    if any(k in name for k in ("Groupcall", "Call", "Phone", "RTMP", "Stream")):
      cls = type(name, (base_err,), {})
      setattr(err_mod, name, cls)
      return cls
    raise AttributeError(f"module 'pyrogram.errors' has no attribute '{name}'")

  err_mod.__getattr__ = _dynamic_getattr


ensure_pytgcalls_errors_patch()

try:
  from pytgcalls import PyTgCalls

  try:
    from pytgcalls.types import GroupCallConfig, MediaStream
  except ImportError:
    GroupCallConfig = None
    MediaStream = None

  try:
    from pytgcalls.types.input_stream import AudioPiped
    from pytgcalls.types.input_stream.quality import HighQualityAudio
  except ImportError:
    AudioPiped = None
    HighQualityAudio = None

  PYTGCALLS_AVAILABLE = True
except ImportError:
  PyTgCalls = None
  GroupCallConfig = None
  MediaStream = None
  AudioPiped = None
  HighQualityAudio = None
  PYTGCALLS_AVAILABLE = False
  print(
      "[!] Warning: 'py-tgcalls' is not installed. /vcjoinall & /vcleaveall"
      " will not work until installed."
  )

# Flask server ko background thread mein start karein taaki Render port active rahe
threading.Thread(target=run_flask, daemon=True).start()

OWNER_ID = int(OWNER_ID)
os.makedirs(SESSION_DIR, exist_ok=True)
DATA_FILE = os.path.join(SESSION_DIR, "bot_access_data.json")
SILENCE_WAV_PATH = os.path.join(SESSION_DIR, "silent_muted_stream.wav")


def ensure_silent_wav(path: str) -> str:
  """Local silent WAV file banata hai taaki external URL fetch fail na ho."""
  if os.path.exists(path) and os.path.getsize(path) > 44:
    return path
  sample_rate = 48000
  num_channels = 2
  sampwidth = 2
  duration_sec = 5
  total_frames = sample_rate * duration_sec
  with wave.open(path, "wb") as wf:
    wf.setnchannels(num_channels)
    wf.setsampwidth(sampwidth)
    wf.setframerate(sample_rate)
    wf.writeframes(struct.pack("<hh", 0, 0) * total_frames)
  return path


SILENCE_AUDIO_PATH = ensure_silent_wav(SILENCE_WAV_PATH)

# Per-user data structures
user_clients: dict[int, dict[str, Client]] = {}
vc_clients: dict[int, object] = {}  # id(client) -> PyTgCalls instance
active_vcs: dict[int, set[tuple[int, int]]] = {}  # user_id -> {(id(client), chat_id)}
login_states: dict[int, dict] = {}
pending_broadcasts: dict[int, str] = {}  # user_id -> "groups" | "all"


def load_access_data() -> dict:
  if not os.path.exists(DATA_FILE):
    return {"sudo_users": [], "user_sessions": {}}
  try:
    with open(DATA_FILE, "r", encoding="utf-8") as f:
      data = json.load(f)
      data.setdefault("sudo_users", [])
      data.setdefault("user_sessions", {})
      return data
  except Exception:
    return {"sudo_users": [], "user_sessions": {}}


def save_access_data(data: dict):
  with open(DATA_FILE, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)


access_data = load_access_data()


def get_sudo_users() -> set[int]:
  return {int(uid) for uid in access_data.get("sudo_users", [])}


def is_authorized(user_id: int) -> bool:
  return user_id == OWNER_ID or user_id in get_sudo_users()


def authorized_filter(_, __, update) -> bool:
  user = getattr(update, "from_user", None)
  return bool(user and is_authorized(user.id))


auth_filter = filters.create(authorized_filter)


def get_clients_for_user(user_id: int) -> list[Client]:
  return list(user_clients.get(user_id, {}).values())


def get_all_clients_flat() -> list[Client]:
  all_c = []
  for cmap in user_clients.values():
    all_c.extend(cmap.values())
  return all_c


def register_user_session(user_id: int, session_name: str):
  uid_str = str(user_id)
  sessions_map = access_data.setdefault("user_sessions", {})
  user_list = sessions_map.setdefault(uid_str, [])
  if session_name not in user_list:
    user_list.append(session_name)
    save_access_data(access_data)


def unregister_all_user_sessions(user_id: int):
  uid_str = str(user_id)
  sessions_map = access_data.setdefault("user_sessions", {})
  if uid_str in sessions_map:
    sessions_map[uid_str] = []
    save_access_data(access_data)


def main_panel_caption(user_id: int) -> str:
  my_accounts = len(get_clients_for_user(user_id))
  my_vcs = len(active_vcs.get(user_id, set()))
  role = "ᴏᴡɴᴇʀ" if user_id == OWNER_ID else "sᴜᴅᴏ ᴜsᴇʀ"
  return (
      "✨ **ʙʀᴏᴀᴅᴄᴀsᴛ ᴍᴀsᴛᴇʀ ᴄᴏɴᴛʀᴏʟ ᴘᴀɴᴇʟ** ✨\n\n"
      f"👑 **ʀᴏʟᴇ:** `{role}`\n"
      "⚡ **ᴍᴏᴅᴇ:** ᴘᴇʀ-ᴜsᴇʀ ɪsᴏʟᴀᴛᴇᴅ + ᴍᴀɴᴜᴀʟ ᴄᴏᴍᴍᴀɴᴅ\n\n"
      "┏ ⚙️ **sʏsᴛᴇᴍ sᴛᴀᴛᴜs:** ᴏɴʟɪɴᴇ (ʀᴜɴɴɪɴɢ)\n"
      f"┣ 📱 **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{my_accounts}`\n"
      f"┣ 🎙️ **ʏᴏᴜʀ ᴀᴄᴛɪᴠᴇ ᴠᴄs:** `{my_vcs}`\n"
      "┗ 🚀 **sᴘᴇᴇᴅ:** ᴍᴀxɪᴍɪᴢᴇᴅ\n\n"
      "_ᴄʜᴏᴏsᴇ ᴀɴ ᴏᴘᴛɪᴏɴ ʙᴇʟᴏᴡ ᴛᴏ ᴘʀᴏᴄᴇᴇᴅ:_"
  )


def main_panel_keyboard(user_id: int) -> InlineKeyboardMarkup:
  rows = [
      [
          InlineKeyboardButton("➕ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", callback_data="add_account"),
          InlineKeyboardButton("📱 ᴍʏ ᴀᴄᴄᴏᴜɴᴛs", callback_data="accounts_list"),
      ],
      [
          InlineKeyboardButton("📊 sᴛᴀᴛs", callback_data="stats"),
          InlineKeyboardButton("📚 ɢᴜɪᴅᴇ & ʜᴇʟᴘ", callback_data="guide"),
      ],
      [
          InlineKeyboardButton("🗑️ ʀᴇᴍᴏᴠᴇ ᴍʏ ᴀᴄᴄs", callback_data="remove_all_cb"),
          InlineKeyboardButton("🛠️ ᴍᴇɴᴜ", callback_data="menu"),
      ],
  ]
  return InlineKeyboardMarkup(rows)


async def send_or_edit(
    message: Message, text: str, reply_markup=None, is_callback: bool = False
):
  if is_callback:
    try:
      if message.photo or message.caption:
        await message.edit_caption(caption=text, reply_markup=reply_markup)
      else:
        await message.edit_text(text=text, reply_markup=reply_markup)
      return
    except Exception:
      pass
  await message.reply(text, reply_markup=reply_markup)


async def _init_vc_for_client(client: Client) -> str | None:
  if not PYTGCALLS_AVAILABLE or PyTgCalls is None:
    return "py-tgcalls not installed"
  ensure_pytgcalls_errors_patch()
  cid = id(client)
  if cid in vc_clients:
    return None
  try:
    call = PyTgCalls(client)
    res = call.start()
    if asyncio.iscoroutine(res):
      await res
    vc_clients[cid] = call
    return None
  except Exception as e:
    err_msg = f"PyTgCalls start error: {e}"
    print(f"[-] {err_msg}")
    return err_msg


async def _start_single_client(
    user_id: int, session_name: str, session_path: str
):
  client = Client(session_path, api_id=API_ID, api_hash=API_HASH)
  try:
    await client.start()
    await _init_vc_for_client(client)
    user_clients.setdefault(user_id, {})[session_name] = client
    print(f"[+] Loaded session '{session_name}' for user {user_id}")
    return client
  except Exception as e:
    print(f"[-] Failed session {session_name} (user {user_id}): {e}")
    return None


async def start_clients():
  user_clients.clear()
  vc_clients.clear()
  active_vcs.clear()

  if not os.path.exists(SESSION_DIR):
    return

  session_tasks = []
  mapped_sessions = set()
  sessions_map = access_data.get("user_sessions", {})

  for uid_str, session_list in sessions_map.items():
    uid = int(uid_str)
    for session_name in session_list:
      session_file = os.path.join(SESSION_DIR, f"{session_name}.session")
      if os.path.exists(session_file):
        mapped_sessions.add(session_name)
        session_path = os.path.join(SESSION_DIR, session_name)
        session_tasks.append(
            _start_single_client(uid, session_name, session_path)
        )

  for filename in sorted(os.listdir(SESSION_DIR)):
    if filename.endswith(".session"):
      session_name = filename[:-8]
      if session_name not in mapped_sessions:
        register_user_session(OWNER_ID, session_name)
        session_path = os.path.join(SESSION_DIR, session_name)
        session_tasks.append(
            _start_single_client(OWNER_ID, session_name, session_path)
        )

  if session_tasks:
    await asyncio.gather(*session_tasks)


async def _stop_single_client(acc: Client):
  cid = id(acc)
  call = vc_clients.pop(cid, None)
  if call is not None:
    try:
      if hasattr(call, "stop"):
        res = call.stop()
        if asyncio.iscoroutine(res):
          await res
    except Exception:
      pass
  try:
    await acc.stop()
  except Exception as e:
    print(f"[-] Error stopping client: {e}")


async def stop_user_clients(user_id: int):
  active_vcs.pop(user_id, None)
  cmap = user_clients.pop(user_id, {})
  if not cmap:
    return
  await asyncio.gather(*(_stop_single_client(acc) for acc in cmap.values()))


async def stop_all_clients():
  active_vcs.clear()
  all_c = get_all_clients_flat()
  user_clients.clear()
  if not all_c:
    return
  await asyncio.gather(*(_stop_single_client(acc) for acc in all_c))


async def fast_restart_system(app: Client):
  await asyncio.gather(
      stop_all_clients(),
      app.stop(),
      return_exceptions=True,
  )
  os.execv(sys.executable, [sys.executable, *sys.argv])


async def main():
  print("[*] Initializing Bot Client...")

  app = Client(
      "bot_controller",
      api_id=API_ID,
      api_hash=API_HASH,
      bot_token=BOT_TOKEN,
      workdir=SESSION_DIR,
  )

  @app.on_message(~auth_filter)
  async def unauthorized_msg(client: Client, message: Message):
    if message.chat.type == ChatType.PRIVATE:
      await message.reply(
          "⛔ **Access Denied!** Ye bot sirf Owner aur authorized Sudo users"
          " ke liye hai."
      )

  @app.on_callback_query(~auth_filter)
  async def unauthorized_cb(client: Client, callback: CallbackQuery):
    await callback.answer("⛔ Access Denied!", show_alert=True)

  @app.on_message(auth_filter & filters.command("start"))
  async def start_cmd(client: Client, message: Message):
    uid = message.from_user.id
    caption = main_panel_caption(uid)
    keyboard = main_panel_keyboard(uid)

    try:
      if START_IMG:
        await message.reply_photo(
            photo=START_IMG, caption=caption, reply_markup=keyboard
        )
      else:
        await message.reply(caption, reply_markup=keyboard)
    except Exception as e:
      print(f"[-] Error sending start photo/message: {e}")
      await message.reply(caption, reply_markup=keyboard)

  # ================= SUDO MANAGEMENT (OWNER ONLY) =================

  @app.on_message(filters.user(OWNER_ID) & filters.command("addsudo"))
  async def add_sudo_cmd(client: Client, message: Message):
    target_id = None
    if message.reply_to_message and message.reply_to_message.from_user:
      target_id = message.reply_to_message.from_user.id
    elif len(message.command) > 1:
      arg = message.command[1].strip()
      if arg.lstrip("-").isdigit():
        target_id = int(arg)
      else:
        try:
          u = await client.get_users(arg)
          target_id = u.id
        except Exception:
          pass

    if not target_id:
      await message.reply(
          "⚠️ **Usage:** `/addsudo <user_id ya @username>` ya kisi user ke"
          " message ko reply karein."
      )
      return

    if target_id == OWNER_ID:
      await message.reply("👑 Aap already **Owner** hain!")
      return

    sudos = access_data.setdefault("sudo_users", [])
    if target_id in sudos:
      await message.reply(f"ℹ️ User `{target_id}` pehle se Sudo list mein hai.")
      return

    sudos.append(target_id)
    save_access_data(access_data)
    await message.reply(
        f"✅ **Sudo Added!**\n\n• **User ID:** `{target_id}`\nAb ye user"
        " apne khud ke accounts add karke broadcast & VC use kar sakta hai."
    )

  @app.on_message(filters.user(OWNER_ID) & filters.command("rmsudo"))
  async def rm_sudo_cmd(client: Client, message: Message):
    target_id = None
    if message.reply_to_message and message.reply_to_message.from_user:
      target_id = message.reply_to_message.from_user.id
    elif len(message.command) > 1:
      arg = message.command[1].strip()
      if arg.lstrip("-").isdigit():
        target_id = int(arg)

    if not target_id:
      await message.reply(
          "⚠️ **Usage:** `/rmsudo <user_id>` ya kisi message ko reply karein."
      )
      return

    sudos = access_data.setdefault("sudo_users", [])
    if target_id not in sudos:
      await message.reply(f"⚠️ User `{target_id}` Sudo list mein nahi hai.")
      return

    sudos.remove(target_id)
    save_access_data(access_data)

    old_sessions = list(user_clients.get(target_id, {}).keys())
    await stop_user_clients(target_id)
    unregister_all_user_sessions(target_id)
    for sname in old_sessions:
      for ext in (".session", ".session-journal"):
        p = os.path.join(SESSION_DIR, f"{sname}{ext}")
        if os.path.exists(p):
          try:
            os.remove(p)
          except Exception:
            pass

    await message.reply(
        f"🗑️ **Sudo Removed:** `{target_id}`\nUske sabhi sessions bhi logout"
        " kar diye gaye hain."
    )

  @app.on_message(filters.user(OWNER_ID) & filters.command("sudolist"))
  async def sudo_list_cmd(client: Client, message: Message):
    sudos = access_data.get("sudo_users", [])
    if not sudos:
      await message.reply("📋 **Sudo List khali hai.**\nUse `/addsudo <user_id>`")
      return

    lines = [f"👑 **ᴏᴡɴᴇʀ:** `{OWNER_ID}`\n\n🛡️ **sᴜᴅᴏ ᴜsᴇʀs ({len(sudos)}):**"]
    for idx, uid in enumerate(sudos, 1):
      acc_count = len(get_clients_for_user(uid))
      lines.append(f"{idx}. `{uid}` — 📱 Accounts: `{acc_count}`")
    await message.reply("\n".join(lines))

  # ================= CALLBACK HANDLER =================

  @app.on_callback_query(auth_filter)
  async def callback_handler(client: Client, callback: CallbackQuery):
    uid = callback.from_user.id
    data = callback.data
    back_kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")]]
    )

    if data == "add_account":
      await send_or_edit(
          callback.message,
          (
              "📲 **sᴇɴᴅ ʏᴏᴜʀ ᴘʜᴏɴᴇ ɴᴜᴍʙᴇʀ ᴡɪᴛʜ ᴄᴏᴜɴᴛʀʏ ᴄᴏᴅᴇ**\n\n_ᴇxᴀᴍᴘʟᴇ:_"
              " `+91xxxxxxxxxx`"
          ),
          reply_markup=back_kb,
          is_callback=True,
      )
      login_states[uid] = {"step": "waiting_phone"}
      await callback.answer()

    elif data == "accounts_list":
      await send_accounts_history(callback.message, uid, is_callback=True)
      await callback.answer()

    elif data == "stats":
      my_accs = len(get_clients_for_user(uid))
      my_vcs = len(active_vcs.get(uid, set()))
      stats_text = (
          "📊 **ʏᴏᴜʀ sʏsᴛᴇᴍ sᴛᴀᴛɪsᴛɪᴄs**\n\n"
          f"• **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{my_accs}`\n"
          f"• **ʏᴏᴜʀ ᴀᴄᴛɪᴠᴇ ᴠᴄs:** `{my_vcs}`\n"
          f"• **ʏᴏᴜʀ ɪᴅ:** `{uid}`\n"
          "• **ɪsᴏʟᴀᴛɪᴏɴ:** ᴏɴʟʏ ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs ᴀʀᴇ ᴜsᴇᴅ"
      )
      if uid == OWNER_ID:
        stats_text += (
            f"\n• **ᴛᴏᴛᴀʟ sᴜᴅᴏ ᴜsᴇʀs:** `{len(get_sudo_users())}`\n"
            f"• **ɢʟᴏʙᴀʟ ᴀᴄᴄᴏᴜɴᴛs:** `{len(get_all_clients_flat())}`"
        )
      await send_or_edit(
          callback.message, stats_text, reply_markup=back_kb, is_callback=True
      )
      await callback.answer()

    elif data == "remove_all_cb":
      await execute_remove_all(callback.message, uid)
      await callback.answer()

    elif data == "guide":
      guide_text = (
          "📚 **ᴄᴏᴍᴘʟᴇᴛᴇ ᴜsᴇʀ ɢᴜɪᴅᴇ**\n\n"
          "1️⃣ **ᴀᴅᴅɪɴɢ ᴀᴄᴄᴏᴜɴᴛs:** Click `➕ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ`, send phone number,"
          " OTP (`1 2 3 4 5`), and 2FA password.\n"
          "2️⃣ **ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀsᴛ:** `/broadcast` ke baad message bhejein.\n"
          "3️⃣ **ꜰᴜʟʟ ʙʀᴏᴀᴅᴄᴀsᴛ:** `/broadcastall` (groups + private).\n"
          "4️⃣ **ᴠᴄ ᴊᴏɪɴ / ʟᴇᴀᴠᴇ:** `/vcjoinall` & `/vcleaveall`."
      )
      await send_or_edit(
          callback.message, guide_text, reply_markup=back_kb, is_callback=True
      )
      await callback.answer()

    elif data == "menu":
      menu_text = (
          "🛠️ **ᴀᴅᴠᴀɴᴄᴇᴅ ᴄᴏɴᴛʀᴏʟ ᴍᴇɴᴜ**\n\n"
          "• `/start` - ᴏᴘᴇɴ ᴍᴀɪɴ ᴘᴀɴᴇʟ\n"
          "• `/addaccount` - ᴀᴅᴅ ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛ\n"
          "• `/accounts` - ᴠɪᴇᴡ ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs\n"
          "• `/broadcast` - ʙʀᴏᴀᴅᴄᴀsᴛ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘs\n"
          "• `/broadcastall` - ʙʀᴏᴀᴅᴄᴀsᴛ ᴛᴏ ɢʀᴏᴜᴘs + ᴘʀɪᴠᴀᴛᴇ\n"
          "• `/vcjoinall` - ᴊᴏɪɴ & ᴍᴜᴛᴇ ᴠᴄ ɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘs\n"
          "• `/vcleaveall` - ʟᴇᴀᴠᴇ ᴠᴄ ɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘs\n"
          "• `/remove_all` - ʟᴏɢᴏᴜᴛ ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs"
      )
      if uid == OWNER_ID:
        menu_text += (
            "\n\n👑 **ᴏᴡɴᴇʀ ᴄᴏᴍᴍᴀɴᴅs:**\n"
            "• `/addsudo <id>` - ᴀᴅᴅ sᴜᴅᴏ ᴜsᴇʀ\n"
            "• `/rmsudo <id>` - ʀᴇᴍᴏᴠᴇ sᴜᴅᴏ ᴜsᴇʀ\n"
            "• `/sudolist` - ᴠɪᴇᴡ sᴜᴅᴏ ᴜsᴇʀs\n"
            "• `/update_all` - ʀᴇsᴛᴀʀᴛ & ʀᴇʟᴏᴀᴅ ʙᴏᴛ"
        )
      menu_kb = InlineKeyboardMarkup([
          [InlineKeyboardButton("➕ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", callback_data="add_account")],
          [InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")],
      ])
      await send_or_edit(
          callback.message, menu_text, reply_markup=menu_kb, is_callback=True
      )
      await callback.answer()

    elif data == "back_home":
      await send_or_edit(
          callback.message,
          main_panel_caption(uid),
          reply_markup=main_panel_keyboard(uid),
          is_callback=True,
      )
      await callback.answer()

  # ================= USER COMMANDS (PER-USER ISOLATED) =================

  @app.on_message(auth_filter & filters.command("accounts"))
  async def accounts_cmd(client: Client, message: Message):
    await send_accounts_history(
        message, message.from_user.id, is_callback=False
    )

  async def send_accounts_history(
      message: Message, user_id: int, is_callback: bool = False
  ):
    my_clients = get_clients_for_user(user_id)
    if not my_clients:
      text = "⚠️ **Aapka koi active account nahi hai!**\n\nUse `/addaccount` to login."
    else:
      text = f"📱 **ʏᴏᴜʀ ᴀᴄᴛɪᴠᴇ ᴀᴄᴄᴏᴜɴᴛs ({len(my_clients)}):**\n\n"
      for idx, acc in enumerate(my_clients, 1):
        try:
          me = await acc.get_me()
          name = f"{me.first_name or ''} {me.last_name or ''}".strip()
          username = f"@{me.username}" if me.username else "No Username"
          phone = (
              f"+{me.phone_number}"
              if getattr(me, "phone_number", None)
              else "Hidden/Unknown"
          )
          text += (
              f"┏ **#{idx}**\n"
              f"┣ 👤 **ɴᴀᴍᴇ:** {name}\n"
              f"┣ 🆔 **ᴜsᴇʀɴᴀᴍᴇ:** {username}\n"
              f"┗ 📞 **ᴘʜᴏɴᴇ:** `{phone}`\n\n"
          )
        except Exception:
          text += (
              f"┏ **#{idx}**\n┗ ⚠️ Session active but info fetch failed.\n\n"
          )

    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("« ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ", callback_data="back_home")]]
    )
    await send_or_edit(
        message, text, reply_markup=keyboard, is_callback=is_callback
    )

  @app.on_message(auth_filter & filters.command("addaccount"))
  async def add_account_cmd(client: Client, message: Message):
    await message.reply(
        "📲 **sᴇɴᴅ ʏᴏᴜʀ ᴘʜᴏɴᴇ ɴᴜᴍʙᴇʀ ᴡɪᴛʜ ᴄᴏᴜɴᴛʀʏ ᴄᴏᴅᴇ**\n\n_ᴇxᴀᴍᴘʟᴇ:_"
        " `+91xxxxxxxxxx`"
    )
    login_states[message.from_user.id] = {"step": "waiting_phone"}

  @app.on_message(auth_filter & filters.command("broadcast"))
  async def broadcast_groups_cmd(client: Client, message: Message):
    uid = message.from_user.id
    if not get_clients_for_user(uid):
      await message.reply(
          "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` se"
          " apni ID add karein."
      )
      return

    if message.reply_to_message:
      await run_broadcast(
          message, uid, message.reply_to_message, target_mode="groups"
      )
      return

    if message.text and len(message.text.strip().split(maxsplit=1)) > 1:
      broadcast_payload = message.text.strip().split(maxsplit=1)[1]
      await run_broadcast_text(
          message, uid, broadcast_payload, target_mode="groups"
      )
      return

    pending_broadcasts[uid] = "groups"
    await message.reply(
        "📢 **ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀsᴛ ᴍᴏᴅᴇ**\n\nAb apna **text ya media message** bhejein"
        " (sirf aapke added accounts ke groups mein jayega)."
    )

  @app.on_message(auth_filter & filters.command("broadcastall"))
  async def broadcast_all_cmd(client: Client, message: Message):
    uid = message.from_user.id
    if not get_clients_for_user(uid):
      await message.reply(
          "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` se"
          " apni ID add karein."
      )
      return

    if message.reply_to_message:
      await run_broadcast(
          message, uid, message.reply_to_message, target_mode="all"
      )
      return

    if message.text and len(message.text.strip().split(maxsplit=1)) > 1:
      broadcast_payload = message.text.strip().split(maxsplit=1)[1]
      await run_broadcast_text(
          message, uid, broadcast_payload, target_mode="all"
      )
      return

    pending_broadcasts[uid] = "all"
    await message.reply(
        "🌐 **ꜰᴜʟʟ ʙʀᴏᴀᴅᴄᴀsᴛ (ɢʀᴏᴜᴘs + ᴘʀɪᴠᴀᴛᴇ)**\n\nAb apna **text ya media"
        " message** bhejein (sirf aapke added accounts ke groups + private"
        " chats mein jayega)."
    )

  async def _join_single_vc_muted(
      user_id: int, acc: Client, chat_id: int
  ) -> tuple[bool, str | None]:
    cid = id(acc)
    call = vc_clients.get(cid)
    if call is None:
      init_err = await _init_vc_for_client(acc)
      call = vc_clients.get(cid)
      if call is None:
        return False, (init_err or "PyTgCalls unavailable")

    audio_path = ensure_silent_wav(SILENCE_WAV_PATH)
    last_err = None

    if hasattr(call, "play") and MediaStream is not None:
      try:
        stream = MediaStream(audio_path, audio_parameters=None)
        if GroupCallConfig is not None:
          await call.play(chat_id, stream, config=GroupCallConfig(muted=True))
        else:
          await call.play(chat_id, stream)
        if hasattr(call, "mute_stream"):
          try:
            await call.mute_stream(chat_id)
          except Exception:
            pass
        active_vcs.setdefault(user_id, set()).add((cid, chat_id))
        return True, None
      except Exception as e1:
        last_err = str(e1)

    if hasattr(call, "join_group_call"):
      try:
        if AudioPiped is not None:
          stream_obj = (
              AudioPiped(audio_path, HighQualityAudio())
              if HighQualityAudio is not None
              else AudioPiped(audio_path)
          )
        elif MediaStream is not None:
          stream_obj = MediaStream(audio_path)
        else:
          stream_obj = audio_path

        await call.join_group_call(chat_id, stream_obj)
        if hasattr(call, "mute"):
          try:
            await call.mute(chat_id)
          except Exception:
            pass
        active_vcs.setdefault(user_id, set()).add((cid, chat_id))
        return True, None
      except Exception as e2:
        last_err = str(e2)

    print(f"[-] Failed joining VC in chat {chat_id}: {last_err}")
    return False, (last_err or "No active VC / permission denied")

  async def _vc_join_for_account(user_id: int, acc: Client):
    group_chat_ids = []
    group_types = {ChatType.GROUP, ChatType.SUPERGROUP}
    try:
      async for dialog in acc.get_dialogs():
        if dialog.chat.type in group_types:
          group_chat_ids.append(dialog.chat.id)
    except Exception as e:
      print(f"[-] Error fetching dialogs for VC join: {e}")
      return 0, 0, 0, [f"Dialog fetch error: {e}"]

    if not group_chat_ids:
      return 0, 0, 0, []

    results = await asyncio.gather(*(
        _join_single_vc_muted(user_id, acc, chat_id)
        for chat_id in group_chat_ids
    ))
    joined = sum(1 for ok, _ in results if ok)
    errors = [err for ok, err in results if not ok and err]
    failed = len(results) - joined
    return len(group_chat_ids), joined, failed, errors

  async def _leave_single_vc(user_id: int, acc: Client, chat_id: int) -> bool:
    cid = id(acc)
    call = vc_clients.get(cid)
    user_vc_set = active_vcs.setdefault(user_id, set())
    if call is None:
      user_vc_set.discard((cid, chat_id))
      return False

    try:
      if hasattr(call, "leave_call"):
        await call.leave_call(chat_id)
      elif hasattr(call, "leave_group_call"):
        await call.leave_group_call(chat_id)
      else:
        return False
      user_vc_set.discard((cid, chat_id))
      return True
    except Exception as e:
      print(f"[-] Failed leaving VC in chat {chat_id}: {e}")
      user_vc_set.discard((cid, chat_id))
      return False

  async def _vc_leave_for_account(user_id: int, acc: Client):
    cid = id(acc)
    user_vc_set = active_vcs.get(user_id, set())
    tracked_chats = [
        chat_id for (acc_id, chat_id) in list(user_vc_set) if acc_id == cid
    ]

    if not tracked_chats:
      group_types = {ChatType.GROUP, ChatType.SUPERGROUP}
      try:
        async for dialog in acc.get_dialogs():
          if dialog.chat.type in group_types:
            tracked_chats.append(dialog.chat.id)
      except Exception:
        pass

    if not tracked_chats:
      return 0, 0, 0

    results = await asyncio.gather(*(
        _leave_single_vc(user_id, acc, chat_id) for chat_id in tracked_chats
    ))
    left = sum(1 for ok in results if ok)
    failed = len(results) - left
    return len(tracked_chats), left, failed

  @app.on_message(auth_filter & filters.command("vcjoinall"))
  async def vc_join_all_cmd(client: Client, message: Message):
    if not PYTGCALLS_AVAILABLE:
      await message.reply(
          "❌ **`py-tgcalls` installed nahi hai!**\nInstall karein: `pip install"
          " py-tgcalls`"
      )
      return

    uid = message.from_user.id
    my_clients = get_clients_for_user(uid)
    if not my_clients:
      await message.reply(
          "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` se"
          " apni ID add karein."
      )
      return

    status_msg = await message.reply(
        "🎙️ **ᴀᴀᴘᴋᴇ ᴀᴄᴄᴏᴜɴᴛs ᴋᴇ ɢʀᴏᴜᴘs ᴍᴇɪɴ ᴍᴜᴛᴇ ᴠᴄ ᴊᴏɪɴ ʜᴏ ʀᴀʜᴀ ʜᴀɪ...**"
    )

    tasks = [_vc_join_for_account(uid, acc) for acc in my_clients]
    results = await asyncio.gather(*tasks)

    total_groups = sum(r[0] for r in results)
    total_joined = sum(r[1] for r in results)
    total_failed = sum(r[2] for r in results)
    sample_errors = []
    for r in results:
      for err in r[3]:
        if err not in sample_errors:
          sample_errors.append(err)
        if len(sample_errors) >= 2:
          break
      if len(sample_errors) >= 2:
        break

    err_note = ""
    if sample_errors and total_joined == 0:
      err_note = "\n\n⚠️ **Reason:** `" + " | ".join(sample_errors) + "`"

    await status_msg.edit(
        "✅ **ᴠᴄ ᴊᴏɪɴ ᴀʟʟ ᴄᴏᴍᴘʟᴇᴛᴇᴅ (ᴍᴜᴛᴇᴅ)!**\n\n"
        f"• **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{len(my_clients)}`\n"
        f"• **ᴛᴏᴛᴀʟ ɢʀᴏᴜᴘs:** `{total_groups}`\n"
        f"• **ᴠᴄ ᴊᴏɪɴᴇᴅ (ᴍᴜᴛᴇ):** `{total_joined}`\n"
        f"• **ꜰᴀɪʟᴇᴅ / ɴᴏ ᴀᴄᴛɪᴠᴇ ᴠᴄ:** `{total_failed}`"
        f"{err_note}"
    )

  @app.on_message(auth_filter & filters.command("vcleaveall"))
  async def vc_leave_all_cmd(client: Client, message: Message):
    if not PYTGCALLS_AVAILABLE:
      await message.reply(
          "❌ **`py-tgcalls` installed nahi hai!**\nInstall karein: `pip install"
          " py-tgcalls`"
      )
      return

    uid = message.from_user.id
    my_clients = get_clients_for_user(uid)
    if not my_clients:
      await message.reply(
          "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` use"
          " karein."
      )
      return

    status_msg = await message.reply(
        "🔇 **ᴀᴀᴘᴋᴇ ᴀᴄᴄᴏᴜɴᴛs ᴋɪ ᴠᴄ ʟᴇᴀᴠᴇ ʜᴏ ʀᴀʜɪ ʜᴀɪ...**"
    )

    tasks = [_vc_leave_for_account(uid, acc) for acc in my_clients]
    results = await asyncio.gather(*tasks)

    total_checked = sum(r[0] for r in results)
    total_left = sum(r[1] for r in results)
    total_failed = sum(r[2] for r in results)

    await status_msg.edit(
        "✅ **ᴠᴄ ʟᴇᴀᴠᴇ ᴀʟʟ ᴄᴏᴍᴘʟᴇᴛᴇᴅ!**\n\n"
        f"• **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{len(my_clients)}`\n"
        f"• **ᴛᴏᴛᴀʟ ᴄʜᴇᴄᴋᴇᴅ:** `{total_checked}`\n"
        f"• **ᴠᴄ ʟᴇꜰᴛ:** `{total_left}`\n"
        f"• **ɴᴏᴛ ɪɴ ᴠᴄ / ꜰᴀɪʟᴇᴅ:** `{total_failed}`"
    )

  @app.on_message(auth_filter & filters.command("remove_all"))
  async def remove_all_cmd(client: Client, message: Message):
    await execute_remove_all(message, message.from_user.id)

  async def execute_remove_all(message: Message, user_id: int):
    session_names = list(user_clients.get(user_id, {}).keys())
    count = len(session_names)
    await stop_user_clients(user_id)
    unregister_all_user_sessions(user_id)

    for sname in session_names:
      for ext in (".session", ".session-journal"):
        fpath = os.path.join(SESSION_DIR, f"{sname}{ext}")
        if os.path.exists(fpath):
          try:
            os.remove(fpath)
          except Exception:
            pass

    await message.reply(
        "🗑️ **ᴀᴀᴘᴋᴇ sᴀʙʜɪ ᴀᴄᴄᴏᴜɴᴛs ʀᴇᴍᴏᴠᴇ & ʟᴏɢᴏᴜᴛ ʜᴏ ɢᴀʏᴇ!**\n\n"
        f"• **ᴄʟᴇᴀʀᴇᴅ sᴇssɪᴏɴs:** `{count}`"
    )

  @app.on_message(filters.user(OWNER_ID) & filters.command("update_all"))
  async def update_all_cmd(client: Client, message: Message):
    await message.reply(
        "⚡ **ꜰᴀsᴛ ᴜᴘᴅᴀᴛɪɴɢ & ʀᴇʟᴏᴀᴅɪɴɢ ᴀʟʟ ᴀᴄᴄᴏᴜɴᴛs...**"
    )
    await fast_restart_system(app)

  # ================= LOGIN & EXPLICIT BROADCAST HANDLER =================

  @app.on_message(
      auth_filter
      & ~filters.command([
          "start",
          "addaccount",
          "accounts",
          "broadcast",
          "broadcastall",
          "vcjoinall",
          "vcleaveall",
          "remove_all",
          "update_all",
          "addsudo",
          "rmsudo",
          "sudolist",
      ])
  )
  async def handle_login_or_broadcast(client: Client, message: Message):
    user_id = message.from_user.id

    if user_id in login_states:
      state = login_states[user_id]
      step = state.get("step")

      if step == "waiting_phone":
        if not message.text:
          await message.reply("❌ **Please send phone number as text.**")
          return

        phone_number = message.text.strip()
        state["phone_number"] = phone_number

        session_name = f"u{user_id}_acc_{phone_number.replace('+', '')}"
        session_path = os.path.join(SESSION_DIR, session_name)
        state["session_name"] = session_name

        temp_client = Client(session_path, api_id=API_ID, api_hash=API_HASH)
        state["temp_client"] = temp_client

        try:
          await temp_client.connect()
          sent_code = await temp_client.send_code(phone_number)
          state["phone_code_hash"] = sent_code.phone_code_hash
          state["step"] = "waiting_otp"
          await message.reply(
              "📩 **ᴇɴᴛᴇʀ ᴏᴛᴘ ᴡɪᴛʜ sᴘᴀᴄᴇs**\n\n_ᴇxᴀᴍᴘʟᴇ:_ `1 2 3 4 5`"
          )
        except Exception as e:
          await message.reply(f"❌ **Error:** `{e}`")
          try:
            await temp_client.disconnect()
          except Exception:
            pass
          login_states.pop(user_id, None)

      elif step == "waiting_otp":
        if not message.text:
          await message.reply("❌ **Please send OTP as text.**")
          return

        otp_code = message.text.replace(" ", "").strip()
        temp_client = state["temp_client"]
        phone_number = state["phone_number"]
        phone_code_hash = state["phone_code_hash"]
        session_name = state["session_name"]

        try:
          await temp_client.sign_in(phone_number, phone_code_hash, otp_code)
          await _init_vc_for_client(temp_client)
          user_clients.setdefault(user_id, {})[session_name] = temp_client
          register_user_session(user_id, session_name)
          login_states.pop(user_id, None)
          await message.reply(
              "✅ **ᴀᴄᴄᴏᴜɴᴛ sᴜᴄᴄᴇssꜰᴜʟʟʏ ᴀᴅᴅᴇᴅ ᴛᴏ ʏᴏᴜʀ ᴘʀᴏꜰɪʟᴇ!**\n"
              f"Your active accounts: `{len(get_clients_for_user(user_id))}`"
          )
        except SessionPasswordNeeded:
          state["step"] = "waiting_2fa"
          await message.reply("🔐 **ᴇɴᴛᴇʀ ᴛᴡᴏ-sᴛᴇᴘ ᴘᴀssᴡᴏʀᴅ**")
        except Exception as e:
          await message.reply(f"❌ **OTP Error:** `{e}`")
          try:
            await temp_client.disconnect()
          except Exception:
            pass
          login_states.pop(user_id, None)

      elif step == "waiting_2fa":
        if not message.text:
          await message.reply("❌ **Please send 2FA password as text.**")
          return

        password = message.text.strip()
        temp_client = state["temp_client"]
        session_name = state["session_name"]

        try:
          await temp_client.check_password(password)
          await _init_vc_for_client(temp_client)
          user_clients.setdefault(user_id, {})[session_name] = temp_client
          register_user_session(user_id, session_name)
          login_states.pop(user_id, None)
          await message.reply(
              "✅ **ᴀᴄᴄᴏᴜɴᴛ sᴜᴄᴄᴇssꜰᴜʟʟʏ ᴀᴅᴅᴇᴅ ᴛᴏ ʏᴏᴜʀ ᴘʀᴏꜰɪʟᴇ!**\n"
              f"Your active accounts: `{len(get_clients_for_user(user_id))}`"
          )
        except Exception as e:
          await message.reply(f"❌ **2FA Error:** `{e}`")
          try:
            await temp_client.disconnect()
          except Exception:
            pass
          login_states.pop(user_id, None)
      return

    if user_id in pending_broadcasts:
      target_mode = pending_broadcasts.pop(user_id)
      await run_broadcast(message, user_id, message, target_mode=target_mode)
      return

    await message.reply(
        "ℹ️ **Direct message par broadcast band hai.**\n"
        "Broadcast karne ke liye pehle command bhejein:\n"
        "• `/broadcast` — Sirf groups mein\n"
        "• `/broadcastall` — Groups + private chats mein"
    )

  async def send_to_target(
      acc: Client,
      chat_id: int,
      source_message: Message | None = None,
      plain_text: str | None = None,
  ):
    broadcast_text = (
        plain_text
        if plain_text is not None
        else (
            (source_message.text or source_message.caption or "")
            if source_message
            else ""
        )
    )
    for _ in range(2):
      try:
        if source_message is not None and source_message.media:
          await acc.copy_message(
              chat_id=chat_id,
              from_chat_id=source_message.chat.id,
              message_id=source_message.id,
          )
        elif broadcast_text:
          await acc.send_message(chat_id=chat_id, text=broadcast_text)
        else:
          return False
        return True
      except FloodWait as fw:
        await asyncio.sleep(fw.value + 1)
      except Exception as e:
        print(f"[-] Failed sending to chat {chat_id}: {e}")
        return False
    return False

  async def broadcast_for_account(
      acc: Client,
      target_mode: str,
      source_message: Message | None = None,
      plain_text: str | None = None,
  ):
    target_chat_ids = []
    group_types = {ChatType.GROUP, ChatType.SUPERGROUP}
    allowed_types = (
        (group_types | {ChatType.PRIVATE}) if target_mode == "all" else group_types
    )

    try:
      async for dialog in acc.get_dialogs():
        if dialog.chat.type in allowed_types:
          target_chat_ids.append(dialog.chat.id)
    except Exception as e:
      print(f"[-] Error fetching dialogs for an account: {e}")
      return 0, 0, 0

    if not target_chat_ids:
      return 0, 0, 0

    results = await asyncio.gather(*(
        send_to_target(
            acc, chat_id, source_message=source_message, plain_text=plain_text
        )
        for chat_id in target_chat_ids
    ))
    success = sum(1 for ok in results if ok)
    fail = len(results) - success
    return len(target_chat_ids), success, fail

  async def run_broadcast(
      reply_target: Message,
      user_id: int,
      source_message: Message,
      target_mode: str = "groups",
  ):
    if source_message.text and source_message.text.startswith("/"):
      return
    my_clients = get_clients_for_user(user_id)
    if not my_clients:
      await reply_target.reply(
          "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` use"
          " karein."
      )
      return

    mode_label = (
        "ɢʀᴏᴜᴘs + ᴘʀɪᴠᴀᴛᴇ" if target_mode == "all" else "ᴀʟʟ ɢʀᴏᴜᴘs"
    )
    status_msg = await reply_target.reply(
        f"⚡ **ʏᴏᴜʀ ʙʀᴏᴀᴅᴄᴀsᴛ ({mode_label}) sᴛᴀʀᴛᴇᴅ...**"
    )
    tasks = [
        broadcast_for_account(acc, target_mode, source_message=source_message)
        for acc in my_clients
    ]
    results = await asyncio.gather(*tasks)

    total_targets = sum(r[0] for r in results)
    total_success = sum(r[1] for r in results)
    total_fail = sum(r[2] for r in results)

    await status_msg.edit(
        f"🚀 **ʙʀᴏᴀᴅᴄᴀsᴛ ({mode_label}) ᴄᴏᴍᴘʟᴇᴛᴇᴅ!**\n\n"
        f"• **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{len(my_clients)}`\n"
        f"• **ᴛᴏᴛᴀʟ ᴛᴀʀɢᴇᴛs:** `{total_targets}`\n"
        f"• **sᴜᴄᴄᴇss:** `{total_success}`\n"
        f"• **ꜰᴀɪʟᴇᴅ:** `{total_fail}`"
    )

  async def run_broadcast_text(
      reply_target: Message,
      user_id: int,
      text_payload: str,
      target_mode: str = "groups",
  ):
    my_clients = get_clients_for_user(user_id)
    if not my_clients:
      await reply_target.reply(
          "⚠️ **Aapka koi active account nahi hai!** Pehle `/addaccount` use"
          " karein."
      )
      return

    mode_label = (
        "ɢʀᴏᴜᴘs + ᴘʀɪᴠᴀᴛᴇ" if target_mode == "all" else "ᴀʟʟ ɢʀᴏᴜᴘs"
    )
    status_msg = await reply_target.reply(
        f"⚡ **ʏᴏᴜʀ ʙʀᴏᴀᴅᴄᴀsᴛ ({mode_label}) sᴛᴀʀᴛᴇᴅ...**"
    )
    tasks = [
        broadcast_for_account(acc, target_mode, plain_text=text_payload)
        for acc in my_clients
    ]
    results = await asyncio.gather(*tasks)

    total_targets = sum(r[0] for r in results)
    total_success = sum(r[1] for r in results)
    total_fail = sum(r[2] for r in results)

    await status_msg.edit(
        f"🚀 **ʙʀᴏᴀᴅᴄᴀsᴛ ({mode_label}) ᴄᴏᴍᴘʟᴇᴛᴇᴅ!**\n\n"
        f"• **ʏᴏᴜʀ ᴀᴄᴄᴏᴜɴᴛs:** `{len(my_clients)}`\n"
        f"• **ᴛᴏᴛᴀʟ ᴛᴀʀɢᴇᴛs:** `{total_targets}`\n"
        f"• **sᴜᴄᴄᴇss:** `{total_success}`\n"
        f"• **ꜰᴀɪʟᴇᴅ:** `{total_fail}`"
    )

  try:
    print("[*] Starting Saved Userbot Sessions...")
    await start_clients()
    print(f"[*] Total loaded broadcast accounts: {len(get_all_clients_flat())}")

    print("[*] Starting Pyrogram Bot Polling...")
    await app.start()
    print("[*] Bot is fully running and listening for commands!")
    await asyncio.Event().wait()
  finally:
    print("[*] Shutting down clients...")
    await stop_all_clients()
    try:
      await app.stop()
    except Exception:
      pass


if __name__ == "__main__":
  try:
    asyncio.run(main())
  except KeyboardInterrupt:
    print("[!] Bot stopped manually.")
