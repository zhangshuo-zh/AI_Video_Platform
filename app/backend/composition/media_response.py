"""Transfer temporary files and any associated quota until the response finishes."""
from contextlib import ExitStack
from pathlib import Path

from starlette.responses import FileResponse


class TemporaryMediaResponse(FileResponse):
    def __init__(self, path: Path, lifetime: ExitStack, **kwargs):
        super().__init__(path, **kwargs)
        self._resources = lifetime.pop_all()

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._resources.close()
