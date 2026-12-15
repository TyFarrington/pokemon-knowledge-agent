"""Per-launch API token for the desktop app (desktop/).

The packaged app starts this backend on a random loopback port with DESKTOP_API_TOKEN set, and its
main process adds the token to every request it forwards from the window. Other local programs
and web pages in a browser can still reach the port but don't know the token, so they get a 401
before any route runs. Unset (the dev setup), nothing changes.
"""

import hmac

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

HEADER = b"x-pka-token"


class DesktopTokenMiddleware:
    # Plain ASGI rather than BaseHTTPMiddleware, so streamed chat responses pass through untouched.
    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.token = token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            sent = next((v for k, v in scope["headers"] if k == HEADER), b"")
            if not hmac.compare_digest(sent, self.token):
                response = JSONResponse({"detail": "Unauthorized"}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
