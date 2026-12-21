"""Validation and canonicalization of untrusted submissions."""

import base64
import binascii
import hashlib
import io
import math
import unicodedata
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from . import config
from .errors import Problem

Image.MAX_IMAGE_PIXELS = config.MAX_PIXELS
warnings.simplefilter("error", Image.DecompressionBombWarning)
DEFAULT_SENDER = "Anonymous"


def parse_submission(data):
    if not isinstance(data, dict) or set(data) not in (
        {"text", "image"},
        {"text", "image", "from"},
    ):
        raise Problem(400, "Invalid submission.")
    if not isinstance(data["text"], str) or not isinstance(data["image"], str):
        raise Problem(400, "Invalid submission.")
    text = normalize_text(data["text"])
    sender = normalize_sender(data.get("from", DEFAULT_SENDER))
    image = decode_image(data["image"]) if data["image"] else None
    if not text and image is None:
        raise Problem(400, "Please add a message or an image.")
    return text, image, sender, fingerprint(text, image)


def normalize_sender(sender):
    if not isinstance(sender, str):
        raise Problem(400, "Invalid sender.")
    sender = unicodedata.normalize("NFC", sender)
    if len(sender) > config.MAX_SENDER or any(
        unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp")
        for char in sender
    ):
        raise Problem(
            400, "Sender must be a single line of up to 120 characters."
        )
    return sender.strip() or DEFAULT_SENDER


def normalize_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFC", text).strip()
    controls = any(
        unicodedata.category(char) in ("Cc", "Cs") and char not in "\n\t"
        for char in text
    )
    if len(text) > config.MAX_TEXT or controls:
        raise Problem(400, "Text is too long or contains control characters.")
    return text


def decode_image(encoded):
    if len(encoded) > 4 * math.ceil(config.MAX_IMAGE / 3):
        raise Problem(413, "Image is too large (maximum 2 MB).")
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > config.MAX_IMAGE:
            raise Problem(413, "Image is too large (maximum 2 MB).")
        return load_image(raw)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise Problem(400, "Image must be one frame, at most 4 MP.") from None
    except (
        ValueError,
        OSError,
        UnidentifiedImageError,
        binascii.Error,
    ):
        raise Problem(400, "Invalid image. Use JPEG, PNG or WebP.") from None


def load_image(raw):
    with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as source:
        if (
            source.width * source.height > config.MAX_PIXELS
            or getattr(source, "n_frames", 1) != 1
        ):
            raise Problem(400, "Image must be one frame, at most 4 MP.")
        source.load()
        source = ImageOps.exif_transpose(source).convert("RGBA")
        image = Image.new("RGB", source.size, "white")
        image.paste(source, mask=source.getchannel("A"))
        return image


def fingerprint(text, image):
    digest = hashlib.sha256()
    encoded = text.encode("utf-8")
    digest.update(len(encoded).to_bytes(4, "big") + encoded)
    if image is not None:
        digest.update(b"image" + image.width.to_bytes(4, "big"))
        digest.update(image.height.to_bytes(4, "big"))
        digest.update(image.tobytes())
    return digest.digest()
