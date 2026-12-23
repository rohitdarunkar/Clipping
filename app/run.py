import os, secrets, socket, threading, webbrowser
from pathlib import Path
import uvicorn

os.chdir(Path(__file__).parent)
key, pin = Path("key.txt"), Path("pin.txt")
if not key.exists():
    key.write_text(input("Paste your free Groq key (console.groq.com) and press Enter: ").strip())
if not pin.exists():
    pin.write_text(str(secrets.randbelow(900000) + 100000))
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    s.connect(("10.255.255.255", 1))
    ip = s.getsockname()[0]
except OSError:
    ip = "127.0.0.1"
os.environ.update(GROQ_API_KEY=key.read_text().strip(), CLIPPER_PIN=pin.read_text().strip(), CLIPPER_IP=ip)
print(f"\nON YOUR PHONE (same Wi-Fi): http://{ip}:8000   PIN: {pin.read_text()} (any username)\n")
threading.Timer(2, webbrowser.open, ["http://127.0.0.1:8000"]).start()
uvicorn.run("app:app", host="0.0.0.0", port=8000)
