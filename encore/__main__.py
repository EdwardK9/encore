import logging
import os

from waitress import serve

from . import __version__, db, sync
from .web import app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
db.init()
if os.environ.get("ENCORE_NO_SCHEDULER") != "1":
    sync.start()
port = int(os.environ.get("PORT", 8477))
logging.info("Encore %s is ready on port %s", __version__, port)
serve(app, host="0.0.0.0", port=port, threads=8, max_request_body_size=300 * 1024 * 1024)
