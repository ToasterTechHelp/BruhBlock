"""Entry point: `uv run python -m bruhblock` starts the review page on 127.0.0.1 and opens it."""

import threading
import webbrowser

import uvicorn

from bruhblock import config
from bruhblock.web.app import create_app


def main() -> None:
    url = f"http://{config.HOST}:{config.PORT}/"
    print(f"BruhBlock: {url}  (Ctrl+C to stop)")
    threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(create_app(), host=config.HOST, port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
