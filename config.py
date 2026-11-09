import os

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
OWNER_ID = int(os.getenv("OWNER_ID", "8724182918"))

# Bot Token (@BotFather se mila hua token)
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")

# Start Image URL
START_IMG = os.getenv(
    "START_IMG", 
    "https://files.catbox.moe/k6237o.jpg"
)

SESSION_DIR = "sessions"
os.makedirs(SESSION_DIR, exist_ok=True)
