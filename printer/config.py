"""Configuration, validated before the server starts."""

import ipaddress
import math
import os
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "9929"))
ORIGIN = os.environ.get("PUBLIC_ORIGIN", f"http://localhost:{PORT}")
PRINTER = os.environ.get("PRINTER_DEVICE", "/dev/usb/lp0")
PRINT_ENABLED = os.environ.get("PRINT_ENABLED", "1")
FONT = os.environ.get(
    "FONT_PATH", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
)
GEO_DB = os.environ.get("GEOIP_DB", "/var/lib/GeoIP/GeoLite2-City.mmdb")
PROXY = os.environ.get("TRUSTED_PROXY_IP", "")
WIDTH = int(os.environ.get("PRINTER_WIDTH_DOTS", "512"))
DPI = int(os.environ.get("PRINTER_DPI", "180"))
ROTATION = int(os.environ.get("PRINTER_ROTATION", "180"))
MAX_HEIGHT = math.floor(DPI * 200 / 25.4)
TEAR_HEIGHT = math.ceil(DPI * 5 / 25.4)
CUTTER_OFFSET = math.ceil(DPI * 20 / 25.4)
MAX_BODY = 3 * 1024 * 1024
MAX_IMAGE = 2 * 1024 * 1024
MAX_PIXELS = 4_000_000
MAX_TEXT = 3000
DAY = 24 * 60 * 60
PRINTS_BEFORE_COOLDOWN = 5
BASE_COOLDOWN = 60
MAX_IPS = 10000
MAX_HASHES = 10000


def validate_configuration():
    """Reject unsafe printer geometry and malformed origins at startup."""
    if not 192 <= WIDTH <= 832 or WIDTH % 8 or not 100 <= DPI <= 600:
        raise SystemExit("Invalid printer width or DPI")
    if ROTATION not in (0, 180):
        raise SystemExit("PRINTER_ROTATION must be 0 or 180")
    if PRINT_ENABLED not in ("0", "1"):
        raise SystemExit("PRINT_ENABLED must be 0 or 1")
    parts = urlsplit(ORIGIN)
    if (
        parts.scheme not in ("http", "https")
        or not parts.netloc
        or parts.path
        or parts.query
        or parts.fragment
        or parts.username
    ):
        raise SystemExit("PUBLIC_ORIGIN must be an origin without a path")


validate_configuration()
if PROXY:
    PROXY = str(ipaddress.ip_address(PROXY))
