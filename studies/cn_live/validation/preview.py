"""Browser QA only uses a new empty temporary account."""

import os
from pathlib import Path
import subprocess
from threading import Thread
from contextlib import contextmanager
from uuid import uuid4
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from ..experiments.ledger import Ledger
from ..experiments.server import App, Handler
from ..strategies.bridge import tickets


@contextmanager
def preview(name, signal=False):
    db = Path(os.environ["TMPDIR"]) / name
    db.touch(exist_ok=False)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        ledger = Ledger(db)
        # Only the HTTP server runs. Never start the SMTP or quotes worker in QA.
        server.app = App(ledger, mail={"recipient": "journal@example.com"})
        if signal:
            ledger.funds(
                dict(kind="calibrate", amount="100000", version="0/0", key=str(uuid4()))
            )
            close = server.app.bridge.current
            order = dict(
                side="BUY",
                symbol="600015.SSE",
                reason="entry",
                signal="2026-12-21",
                day="2099-01-01",
                submitted=999999,
                limit=10,
                atr=0.5,
            )
            paper = dict(
                close["paper"],
                number="099",
                asof="2026-12-22",
                guard02=dict(orders=[], conditional=[order]),
            )
            server.app.bridge.apply(
                dict(close, paper=paper, signals=list(tickets(paper)), digest="test")
            )
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    with (
        patch("studies.cn_live.experiments.alerts.connect") as transport,
        preview("browser.sqlite") as normal,
        preview("suggestion.sqlite", True) as suggestion,
    ):
        transport.return_value.__enter__.return_value.noop.return_value = (250, b"OK")
        subprocess.run(
            [
                "node",
                Path(__file__).with_name("browser.cjs"),
                normal,
                suggestion,
            ],
            check=True,
        )
