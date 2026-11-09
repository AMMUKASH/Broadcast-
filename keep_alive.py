from flask import Flask
import os

app = Flask(__name__)

@app.route('/')
def home():
    return "🤖 Broadcast Bot is Alive and Running!"

def keep_alive():
    port = int(os.environ.get("PORT", 10000))
    # Render ke liye host '0.0.0.0' aur port dynamic / 10000 zaroori hai
    app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False)
