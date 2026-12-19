"""Exercise asynchronous printer writes without accessing real hardware."""

import select
import unittest
from unittest.mock import patch

from printer import raster


class FakeUSB:
    def __init__(self):
        self.pending = None
        self.closed_pending = None
        self.writes = []
        self.delivered = []

    def complete(self):
        if self.pending is not None:
            self.delivered.append(self.pending)
            self.pending = None

    def select(self, readers, writers, errors, timeout):
        self.complete()
        return [], writers, []

    def write(self, fd, data):
        if self.pending is not None:
            raise AssertionError("overlapping USB writes")
        self.pending = data
        self.writes.append(data)
        return len(data)

    def close(self, fd):
        self.closed_pending = self.pending is not None

    def poll(self):
        return FakePoll(self)


class FakePoll:
    def __init__(self, usb):
        self.usb = usb

    def register(self, fd, events):
        self.fd = fd

    def poll(self, timeout):
        self.usb.complete()
        return [(self.fd, select.POLLOUT)]


class PrinterIOTests(unittest.TestCase):
    def test_device_is_drained_before_close(self):
        usb = FakeUSB()
        with (
            patch.object(raster.os, "open", return_value=42),
            patch.object(raster.os, "write", side_effect=usb.write),
            patch.object(raster.os, "close", side_effect=usb.close),
            patch.object(raster.fcntl, "flock"),
            patch.object(raster.select, "select", side_effect=usb.select),
            patch.object(raster.select, "poll", side_effect=usb.poll),
        ):
            with raster.printer_device() as fd:
                raster.write_printer(fd, [b"header", b"pixels"])
        self.assertEqual(usb.writes, [b"header", b"pixels"])
        self.assertEqual(usb.delivered, [b"header", b"pixels"])
        self.assertFalse(usb.closed_pending)

    @patch("printer.raster.select.poll")
    def test_drain_timeout_raises(self, poll):
        poll.return_value.poll.return_value = []
        with self.assertRaises(OSError):
            raster.drain_printer(42)

    @patch("printer.raster.select.poll")
    def test_drain_disconnect_raises(self, poll):
        flags = select.POLLOUT | select.POLLHUP
        poll.return_value.poll.return_value = [(42, flags)]
        with self.assertRaises(OSError):
            raster.drain_printer(42)


if __name__ == "__main__":
    unittest.main()
