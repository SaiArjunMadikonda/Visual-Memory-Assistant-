"""Open the local workspace, starting a single server if needed."""
import json
import threading
import time
import urllib.error
import urllib.request
import webbrowser

import uvicorn

from weights import prepare_model

URL = "http://127.0.0.1:8731"


def running():
    try:
        with urllib.request.urlopen(URL + "/api/info", timeout=.5) as response:
            return json.load(response).get("app") == "Visual Memory Assistant"
    except (OSError, ValueError):
        return False


def open_when_ready():
    for _ in range(100):
        if running():
            webbrowser.open(URL)
            return
        time.sleep(.15)


if __name__ == "__main__":
    if running():
        webbrowser.open(URL)
    else:
        prepare_model()
        threading.Thread(target=open_when_ready, daemon=True).start()
        uvicorn.run("server:app", host="127.0.0.1", port=8731)
