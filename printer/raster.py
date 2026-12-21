"""Render a bounded receipt and send ESC/POS raster and cut commands."""

import fcntl
import math
import os
import select
import time
from contextlib import contextmanager

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import config
from .errors import Problem

FONT = ImageFont.truetype(config.FONT, 22)
SMALL_FONT = ImageFont.truetype(config.FONT, 17)
MARGIN = 12
LINE_HEIGHT = 29
SMALL_HEIGHT = 23
RASTER_ROWS = 128
CUT_COMMAND = b"\x1dV\x00"


class PrinterBusy(Exception):
    """Another cooperating process is using the printer."""


def wrap(text, font):
    """Wrap without dropping text, including very long words."""
    draw = ImageDraw.Draw(Image.new("1", (1, 1)))
    result = []
    for paragraph in text.split("\n"):
        line = ""
        for char in paragraph.expandtabs(4):
            if line and draw.textlength(line + char, font=font) > text_width():
                result.append(line)
                line = char
            else:
                line += char
        result.append(line)
    return result


def text_width():
    return config.WIDTH - 2 * MARGIN


def metadata_values(location, timestamp, sender):
    location = "".join(c if c.isprintable() else "?" for c in location[:240])
    return {
        "from": sender,
        "location": location,
        "timestamp": timestamp,
    }


def metadata_lines(values):
    metadata = (
        f"From: {values['from']}\n"
        f"Location: {values['location']}\nTimestamp: {values['timestamp']}"
    )
    return wrap(metadata, SMALL_FONT)


def receipt_height(lines, info, image):
    fixed = MARGIN + config.TEAR_HEIGHT + len(lines) * LINE_HEIGHT
    fixed += len(info) * SMALL_HEIGHT + 20
    remaining = config.MAX_HEIGHT - config.CUTTER_OFFSET - fixed
    if remaining < (48 if image is not None else 0):
        raise Problem(400, "Message is too long to fit within 20 cm.")
    if image is not None:
        image = fit_image(image, remaining)
        fixed += image.height
    return fixed, image


def fit_image(image, available_height):
    """Use the printable width without exceeding the receipt height."""
    scale = min(text_width() / image.width, available_height / image.height)
    width = max(1, min(text_width(), math.floor(image.width * scale)))
    height = max(1, min(available_height, math.floor(image.height * scale)))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def draw_lines(draw, lines, y, font, line_height):
    for line in lines:
        draw.text((MARGIN, y), line, font=font, fill=0)
        y += line_height
    return y


def render(text, image, metadata):
    lines = wrap(text, FONT) if text else []
    info = metadata_lines(metadata)
    height, image = receipt_height(lines, info, image)
    canvas = Image.new("L", (config.WIDTH, height), "white")
    draw = ImageDraw.Draw(canvas)
    # Keep the visible cut margin after the content in either paper direction.
    y = config.TEAR_HEIGHT if config.ROTATION == 180 else MARGIN
    if image is not None:
        canvas.paste(
            ImageOps.grayscale(image), ((config.WIDTH - image.width) // 2, y)
        )
        y += image.height
    y = draw_lines(draw, lines, y, FONT, LINE_HEIGHT) + 10
    draw.line((MARGIN, y, config.WIDTH - MARGIN, y), fill=0, width=1)
    draw_lines(draw, info, y + 10, SMALL_FONT, SMALL_HEIGHT)
    return canvas.convert("1", dither=Image.Dither.FLOYDSTEINBERG)


def raster_header(width_bytes, height):
    return (
        b"\x1dv0\x00"
        + width_bytes.to_bytes(2, "little")
        + height.to_bytes(2, "little")
    )


def raster_commands(canvas):
    """Use bounded raster stripes followed by a full-cut command."""
    if (
        canvas.mode != "1"
        or canvas.width != config.WIDTH
        or canvas.width % 8
        or not 0 < canvas.height <= config.MAX_HEIGHT - config.CUTTER_OFFSET
    ):
        raise ValueError("Invalid printer raster")
    if config.ROTATION == 180:
        canvas = canvas.transpose(Image.Transpose.ROTATE_180)
    commands = [b"\x1b@\x1ba\x01"]
    for top in range(0, canvas.height, RASTER_ROWS):
        stripe = canvas.crop(
            (0, top, canvas.width, min(top + RASTER_ROWS, canvas.height))
        )
        commands.append(raster_header(canvas.width // 8, stripe.height))
        commands.append(bytes(byte ^ 0xFF for byte in stripe.tobytes()))
    return [*commands, *cutter_feed_commands(), CUT_COMMAND]


def cutter_feed_commands():
    """Advance the visible margin from the print head to the cutter."""
    commands = []
    for top in range(0, config.CUTTER_OFFSET, RASTER_ROWS):
        rows = min(RASTER_ROWS, config.CUTTER_OFFSET - top)
        commands.append(raster_header(config.WIDTH // 8, rows))
        commands.append(bytes(config.WIDTH // 8 * rows))
    return commands


@contextmanager
def printer_device():
    """Take a nonblocking advisory lock on the printer device."""
    fd = os.open(config.PRINTER, os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise PrinterBusy from None
        yield fd
    finally:
        os.close(fd)


def write_printer(fd, commands):
    for command in commands:
        write_all(fd, command)
    drain_printer(fd)


def drain_printer(fd):
    """Wait for the final nonblocking USB transfer before closing the device."""
    poller = select.poll()
    poller.register(fd, select.POLLOUT)
    events = poller.poll(30_000)
    if not events:
        raise OSError("printer drain timed out")
    flags = events[0][1]
    errors = select.POLLERR | select.POLLHUP | select.POLLNVAL
    if flags & errors or not flags & select.POLLOUT:
        raise OSError("printer disconnected during transfer")


def write_all(fd, command):
    offset = 0
    deadline = time.monotonic() + 30
    while offset < len(command):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
            raise OSError("printer write timed out")
        try:
            written = os.write(fd, command[offset:])
        except BlockingIOError:
            continue
        if written <= 0:
            raise OSError("printer write failed")
        offset += written
