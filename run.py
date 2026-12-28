"""Start the app and open it in the browser. Double-click target for the desktop shortcut."""

import threading
import webbrowser

import uvicorn

from app.config import HOST, PORT

if __name__ == "__main__":
    threading.Timer(1.5, lambda: webbrowser.open(f"http://{HOST}:{PORT}/")).start()
    # Bound to 127.0.0.1: nothing else on the network can connect.
    uvicorn.run("app.main:app", host=HOST, port=PORT, log_level="warning", server_header=False)
