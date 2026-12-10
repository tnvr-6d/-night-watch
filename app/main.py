"""ASGI entry point: GET /health and POST /decide. Run with exactly one worker, state is in memory."""
import logging

from .engine import Engine

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("night-watch")
engine = Engine()


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            m = await receive()
            await send({"type": m["type"] + ".complete"})
            if m["type"] == "lifespan.shutdown":
                return
    if scope["type"] != "http":
        return
    path, method = scope["path"].rstrip("/") or "/", scope["method"]
    if path in ("/health", "/") and method in ("GET", "HEAD"):
        status, body = 200, b'{"status":"ok"}'
    elif path == "/decide" and method == "POST":
        raw = b""
        while True:
            m = await receive()
            if m["type"] == "http.disconnect":
                return
            raw += m.get("body", b"")
            if not m.get("more_body"):
                break
        try:
            status, body = await engine.decide(raw)
        except Exception:
            log.exception("decide failed")
            status, body = 500, b'{"error":"INTERNAL"}'
    else:
        status, body = 404, b'{"error":"NOT_FOUND"}'
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": b"" if method == "HEAD" else body})
