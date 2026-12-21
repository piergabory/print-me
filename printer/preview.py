"""Stateless proof that the exact receipt was shown before printing."""

import base64
import hashlib
import hmac
import io
import secrets

SECRET = secrets.token_bytes(32)


def token_for(digest, canvas, timestamp):
    dimensions = canvas.width.to_bytes(4, "big")
    dimensions += canvas.height.to_bytes(4, "big")
    content = digest + dimensions + canvas.tobytes() + timestamp.encode("ascii")
    signature = hmac.new(SECRET, content, hashlib.sha256).hexdigest()
    return f"{timestamp}|{signature}"


def matches(token, digest, canvas, timestamp):
    return hmac.compare_digest(token, token_for(digest, canvas, timestamp))


def encoded_image(canvas):
    output = io.BytesIO()
    canvas.save(output, format="PNG")
    return base64.b64encode(output.getvalue()).decode("ascii")
