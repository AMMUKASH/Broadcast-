from flask import Flask
import threading

app = Flask(__name__)

@app.route('/')
def home():
    return "🤖 Broadcast Bot with Bot Token is Alive and Running!"

def run():
    app.run(host='0.0.0.0', port=10000)

def keep_alive():
    t = threading.Thread(target=run)
    t.daemon = True
    t.start()
