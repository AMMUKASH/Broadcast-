import asyncio
import os

# Python 3.14+ MainThread event loop fix (Pyrogram/Pyrofork import hone se pehle)
try:
    MAIN_LOOP = asyncio.get_event_loop()
    if MAIN_LOOP.is_closed():
        raise RuntimeError("Loop closed")
except RuntimeError:
    MAIN_LOOP = asyncio.new_event_loop()
    asyncio.set_event_loop(MAIN_LOOP)

API_ID = int(os.getenv("API_ID", "38138069"))
API_HASH = os.getenv("API_HASH", "2ed313ebcc45cbcf65d1fc736ec71681")
OWNER_ID = int(os.getenv("OWNER_ID", "8724182918"))

# Bot Token (@BotFather se mila hua token)
BOT_TOKEN = os.getenv(
    "BOT_TOKEN", "9114181495:AAHbMhj5p0FXhpaU0T8XMQHZS5bNNvKCIVc"
)

# Start Image URL
START_IMG = os.getenv("START_IMG", "https://files.catbox.moe/nlluhz.jpg")

# Update & Support Links
UPDATE_LINK = os.getenv("UPDATE_LINK", "https://t.me/NovaBot_Update")
SUPPORT_LINK = os.getenv("SUPPORT_LINK", "https://t.me/+C7gu3hgdX3ljNTZh")

# MongoDB Configuration
MONGO_URI = os.getenv(
    "MONGO_URI",
    "mongodb+srv://gyt31202_db_user:B3WGTyQXfiu4N17D@nova.xrm7mhz.mongodb.net/nova_bot?retryWrites=true&w=majority",
)
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "nova_bot")

SESSION_DIR = os.getenv("SESSION_DIR", "sessions")
os.makedirs(SESSION_DIR, exist_ok=True)

PORT = int(os.getenv("PORT", "8080"))
DATA_FILE = os.path.join(SESSION_DIR, "bot_access_data.json")

# PyTgCalls availability flag
PYTGCALLS_IMPORT_ERROR: str | None = None
try:
    from pytgcalls import PyTgCalls
    from pytgcalls.types import AudioQuality, MediaStream
except Exception as e:
    PyTgCalls = None
    AudioQuality = None
    MediaStream = None
    PYTGCALLS_IMPORT_ERROR = str(e)

# MongoDB client setup (optional helper if pymongo / motor is installed)
MONGO_CLIENT = None
MONGO_DB = None
MONGO_IMPORT_ERROR: str | None = None

try:
    from pymongo import MongoClient

    MONGO_CLIENT = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
    MONGO_DB = MONGO_CLIENT[MONGO_DB_NAME]
except Exception as e:
    MONGO_IMPORT_ERROR = str(e)

# Shared runtime state
user_clients: dict[int, dict[str, object]] = {}
user_calls: dict[int, dict[str, object]] = {}
active_vcs: dict[int, set[tuple[int, int]]] = {}
login_states: dict[int, dict] = {}
pending_broadcasts: dict[int, str] = {}
