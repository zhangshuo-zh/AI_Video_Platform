"""Child entry point. Run exclusively inside the private macOS profile."""

import asyncio
import json
import os
from pathlib import Path
import socket
import sys


def main():
    kind, app, control = sys.argv[1:]
    info = json.load(sys.stdin)
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(app) / "backend")]
    if kind == "init":
        from preview_data import prepare

        prepare(info["mode"], Path(info["source"]) if info["source"] else None)
        return
    import uvicorn
    from main import app as platform
    from preview_web import wrap

    # Never delegate the instance lease or listener to spawned utilities.
    os.set_inheritable(info["lease"], False)
    listener = socket.socket(fileno=info["fd"])
    listener.set_inheritable(False)
    preview = wrap(
        platform,
        port=info["port"],
        token=info["token"],
        label=info["label"],
        mode=info["mode"],
    )
    server = uvicorn.Server(
        uvicorn.Config(
            preview,
            access_log=False,
            log_level="warning",
            proxy_headers=False,
            ws="none",
            timeout_graceful_shutdown=8,
            headers=[("X-Preview-Run", info["run"])],
        )
    )

    async def supervise():
        running = asyncio.create_task(server.serve(sockets=[listener]))
        while not running.done():
            try:
                if Path(control).read_text() == info["run"]:
                    server.should_exit = True
            except OSError:
                server.should_exit = True
            await asyncio.sleep(0.2)
        await running

    asyncio.run(supervise())


if __name__ == "__main__":
    main()
