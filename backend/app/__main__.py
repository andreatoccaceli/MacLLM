import logging

import uvicorn

from .config import load
from .main import create_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = load()
    logging.getLogger("local-chat").info("Chat page: http://localhost:%s", settings.port)
    # Only this Mac can connect. Other devices come in through SSH, which ends here.
    # Do not change the address: the app itself has no password.
    uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port,
                log_level="warning", timeout_graceful_shutdown=3)
