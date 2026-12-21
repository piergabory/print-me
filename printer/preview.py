"""Stateless proof that the exact receipt was shown before printing."""

import base64
import hashlib
import hmac
import io
import secrets

from . import config

SECRET = secrets.token_bytes(32)


def token_for(digest, canvas):
    dimensions = canvas.width.to_bytes(4, "big")
    dimensions += canvas.height.to_bytes(4, "big")
    content = digest + dimensions + canvas.tobytes()
    return hmac.new(SECRET, content, hashlib.sha256).hexdigest()


def matches(token, digest, canvas):
    return hmac.compare_digest(token, token_for(digest, canvas))


def encoded_image(canvas):
    # The cutter removes the final feed; rotation puts it at the preview top.
    top = config.TEAR_HEIGHT if config.ROTATION == 180 else 0
    bottom = canvas.height if top else canvas.height - config.TEAR_HEIGHT
    visible = canvas.crop((0, top, canvas.width, bottom))
    output = io.BytesIO()
    visible.save(output, format="PNG")
    return base64.b64encode(output.getvalue()).decode("ascii")
