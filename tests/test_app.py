import base64
import http.client
import io
import json
import threading
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import call, patch

from PIL import Image

from printer import config, geo, preview, raster, submission, web
from printer.errors import Problem
from printer.state import PrintState


def encoded_image(image, image_format="PNG", **options):
    output = io.BytesIO()
    image.save(output, format=image_format, **options)
    return base64.b64encode(output.getvalue()).decode()


def printable_preview(encoded):
    image = Image.open(io.BytesIO(base64.b64decode(encoded)))
    if config.ROTATION == 180:
        image = image.transpose(Image.Transpose.ROTATE_180)
    return bytes(byte ^ 0xFF for byte in image.tobytes())


def sample_metadata():
    return raster.metadata_values(
        "Test City, Test Region, Earth",
        "2026-12-21T12:34:56+00:00",
        "Alex",
    )


def location_record(city=None, region=None, country=None):
    return SimpleNamespace(
        city=SimpleNamespace(name=city),
        subdivisions=SimpleNamespace(
            most_specific=SimpleNamespace(name=region)
        ),
        country=SimpleNamespace(name=country),
        street="123 Private Street",
    )


class GeoTests(unittest.TestCase):
    def lookup(self, database_type, record):
        reader = unittest.mock.MagicMock()
        reader.metadata.return_value.database_type = database_type
        reader.city.return_value = reader.country.return_value = record
        with patch.object(geo.geoip2.database, "Reader") as factory:
            factory.return_value.__enter__.return_value = reader
            result = geo.location_for("1.1.1.1")
        return result, reader

    def test_city_record_uses_only_city_region_and_country(self):
        record = location_record("Paris", "Ile-de-France", "France")
        result, reader = self.lookup("GeoLite2-City", record)
        self.assertEqual(result, "Paris, Ile-de-France, France")
        reader.city.assert_called_once_with("1.1.1.1")

    def test_missing_city_components_are_omitted(self):
        for record, expected in (
            (
                location_record(region="Region", country="Country"),
                "Region, Country",
            ),
            (location_record(city="City"), "City"),
            (location_record(), "Unknown"),
        ):
            with self.subTest(expected=expected):
                result, _ = self.lookup("GeoLite2-City", record)
                self.assertEqual(result, expected)

    def test_country_database_remains_supported(self):
        record = SimpleNamespace(country=SimpleNamespace(name="France"))
        result, reader = self.lookup("GeoLite2-Country", record)
        self.assertEqual(result, "France")
        reader.country.assert_called_once_with("1.1.1.1")
        reader.city.assert_not_called()


class StateTests(unittest.TestCase):
    def setUp(self):
        self.state = PrintState()

    def test_cooldown_starts_after_five_prints_and_doubles(self):
        for index in range(5):
            self.state.reserve("1.2.3.4", bytes([index]), 100)
        with self.assertRaises(Problem) as error:
            self.state.reserve("1.2.3.4", b"next", 159)
        self.assertEqual(error.exception.status, 429)
        self.assertEqual(error.exception.retry, 1)
        self.state.reserve("1.2.3.4", b"next", 160)
        self.assertEqual(self.state.ip_state["1.2.3.4"][2], 280)

    def test_rate_resets_after_day(self):
        for index in range(5):
            self.state.reserve("1.2.3.4", bytes([index]), 100)
        self.state.reserve("1.2.3.4", b"next", 100 + config.DAY)
        self.assertEqual(self.state.ip_state["1.2.3.4"][1], 1)
        self.state.reserve("1.2.3.4", b"another", 100 + config.DAY)

    def test_cooldowns_are_per_ip_and_duplicates_do_not_count(self):
        self.state.reserve("1.2.3.4", b"first", 100)
        with self.assertRaises(Problem) as error:
            self.state.reserve("1.2.3.4", b"first", 100)
        self.assertEqual(error.exception.status, 409)
        for index in range(4):
            self.state.reserve("1.2.3.4", bytes([index]), 100)
        self.state.reserve("5.6.7.8", b"other", 100)
        with self.assertRaises(Problem) as error:
            self.state.reserve("1.2.3.4", b"next", 100)
        self.assertEqual(error.exception.status, 429)

    def test_duplicates_are_global_and_normalized(self):
        first = submission.fingerprint("café", None)
        text = submission.normalize_text(" cafe\u0301\r\n")
        second = submission.fingerprint(text, None)
        self.assertEqual(first, second)
        self.state.reserve("1.1.1.1", first, 1)
        with self.assertRaises(Problem) as error:
            self.state.reserve("2.2.2.2", second, 1)
        self.assertEqual(error.exception.status, 409)

    def test_capacity_fails_closed(self):
        with patch.object(config, "MAX_HASHES", 1):
            self.state.reserve("1.1.1.1", b"a", 1)
            with self.assertRaises(Problem) as error:
                self.state.reserve("2.2.2.2", b"b", 1)
            self.assertEqual(error.exception.status, 503)

    def test_ip_capacity_fails_closed(self):
        with patch.object(config, "MAX_IPS", 1):
            self.state.reserve("1.1.1.1", b"a", 1)
            with self.assertRaises(Problem) as error:
                self.state.reserve("2.2.2.2", b"b", 1)
            self.assertEqual(error.exception.status, 503)


class SubmissionTests(unittest.TestCase):
    def test_jpeg_is_accepted(self):
        image = Image.new("RGB", (40, 30), "red")
        encoded = encoded_image(image, image_format="JPEG")
        _, decoded, _, _ = submission.parse_submission(
            {"text": "", "image": encoded}
        )
        self.assertEqual(decoded.size, (40, 30))

    def test_oversized_images_are_rejected_with_clear_error(self):
        image = Image.new("RGB", (3000, 3000), "white")
        encoded = encoded_image(image, image_format="JPEG")
        with self.assertRaises(Problem) as error:
            submission.parse_submission({"text": "", "image": encoded})
        self.assertIn("4 MP", error.exception.message)

    def test_image_encoding_does_not_change_digest(self):
        image = Image.new("RGB", (40, 30), "red")
        first = encoded_image(image, compress_level=0)
        second = encoded_image(image, compress_level=9)
        first = submission.parse_submission({"text": "", "image": first})[3]
        second = submission.parse_submission({"text": "", "image": second})[3]
        self.assertEqual(first, second)

    def test_invalid_images_are_rejected(self):
        encoded = base64.b64encode(b"not an image").decode()
        with self.assertRaises(Problem):
            submission.parse_submission({"text": "", "image": encoded})

    def test_empty_submission_is_rejected(self):
        with self.assertRaises(Problem):
            submission.parse_submission(
                {"text": "  ", "image": "", "from": "Alex"}
            )

    def test_sender_is_trimmed_and_normalized(self):
        self.assertEqual(submission.normalize_sender("  Zoe\u0308  "), "Zoë")
        self.assertEqual(submission.normalize_sender("  "), "Anonymous")

    def test_sender_must_be_bounded_single_line_text(self):
        for sender in (None, "x" * 121, "A\nB", "A\u2028B", "A\ud800B"):
            with self.subTest(sender=sender), self.assertRaises(Problem):
                submission.normalize_sender(sender)

    def test_sender_does_not_change_the_duplicate_digest(self):
        data = {"text": "hello", "image": ""}
        _, _, _, anonymous_digest = submission.parse_submission(data)
        _, _, _, signed_digest = submission.parse_submission(
            {**data, "from": "Alex"}
        )
        self.assertEqual(signed_digest, anonymous_digest)


class RasterTests(unittest.TestCase):
    def test_location_preserves_unicode_without_control_characters(self):
        values = raster.metadata_values("Zürich\nCH", "t", "Anonymous")
        self.assertEqual(values["location"], "Zürich?CH")

    def test_receipt_contains_sender_metadata(self):
        with (
            patch.object(config, "WIDTH", 512),
            patch.object(raster, "draw_lines", wraps=raster.draw_lines) as draw,
        ):
            raster.render("hello", None, sample_metadata())
        lines = draw.call_args_list[-1].args[1]
        self.assertEqual(
            lines,
            [
                "From: Alex",
                "Location: Test City, Test Region, Earth",
                "Timestamp: 2026-12-21T12:34:56+00:00",
            ],
        )

    def test_grayscale_image_is_dithered_for_the_printer(self):
        image = Image.new("RGB", (100, 100), (128, 128, 128))
        canvas = raster.render("", image, sample_metadata())
        top = config.TEAR_HEIGHT if config.ROTATION == 180 else raster.MARGIN
        colors = {
            canvas.getpixel((x, y))
            for x in range(20, 120)
            for y in range(top + 1, top + 101)
        }
        self.assertEqual(colors, {0, 255})

    def test_cutter_feed_follows_content_in_both_orientations(self):
        for rotation in (0, 180):
            with self.subTest(rotation=rotation):
                with patch.object(config, "ROTATION", rotation):
                    image = Image.new("RGB", (40, 30), "black")
                    canvas = raster.render("hello", image, sample_metadata())
                    commands = raster.raster_commands(canvas)
                pixels = b"".join(commands[2::2])
                row_size = canvas.width // 8
                feed_size = row_size * (
                    config.TEAR_HEIGHT + config.CUTTER_OFFSET
                )
                self.assertEqual(pixels[-feed_size:], bytes(feed_size))
                last_rows = raster.SMALL_HEIGHT if rotation == 0 else 1
                content_end = pixels[-feed_size - row_size * last_rows :]
                self.assertTrue(any(content_end[:-feed_size]))
                self.assertLessEqual(
                    canvas.height + config.CUTTER_OFFSET, config.MAX_HEIGHT
                )

    def test_cutter_feed_is_at_least_5mm(self):
        millimeters = config.TEAR_HEIGHT * 25.4 / config.DPI
        self.assertGreaterEqual(millimeters, 5)
        self.assertLess(millimeters, 5 + 25.4 / config.DPI)

    def test_cutter_offset_is_at_least_20mm(self):
        millimeters = config.CUTTER_OFFSET * 25.4 / config.DPI
        self.assertGreaterEqual(millimeters, 20)
        self.assertLess(millimeters, 20 + 25.4 / config.DPI)

    def test_receipt_height_excludes_trailing_padding(self):
        info = raster.metadata_lines(sample_metadata())
        expected = raster.MARGIN + config.TEAR_HEIGHT + raster.LINE_HEIGHT + 20
        expected += len(info) * raster.SMALL_HEIGHT
        for rotation in (0, 180):
            with self.subTest(rotation=rotation):
                with patch.object(config, "ROTATION", rotation):
                    canvas = raster.render("hello", None, sample_metadata())
                self.assertEqual(canvas.height, expected)

    def test_preview_includes_cutter_feed_in_both_orientations(self):
        for rotation in (0, 180):
            with self.subTest(rotation=rotation):
                with patch.object(config, "ROTATION", rotation):
                    canvas = raster.render("hello", None, sample_metadata())
                    encoded = preview.encoded_image(canvas)
                shown = Image.open(io.BytesIO(base64.b64decode(encoded)))
                self.assertEqual(shown.size, canvas.size)
                self.assertEqual(shown.tobytes(), canvas.tobytes())

    def test_small_image_fills_the_printable_width(self):
        image = Image.new("RGB", (240, 72), "black")
        resized = raster.fit_image(image, config.MAX_HEIGHT)
        self.assertEqual(resized.width, raster.text_width())
        self.assertLessEqual(resized.height, config.MAX_HEIGHT)

    def test_tall_image_respects_available_height(self):
        image = Image.new("RGB", (100, 1000), "black")
        resized = raster.fit_image(image, 150)
        self.assertEqual(resized.height, 150)
        self.assertLessEqual(resized.width, raster.text_width())

    def test_print_rotation_is_configurable(self):
        canvas = Image.new("1", (config.WIDTH, 2), 1)
        canvas.putpixel((0, 0), 0)
        with patch.object(config, "ROTATION", 180):
            data = raster.raster_commands(canvas)[2]
            self.assertEqual(data[:-1], bytes(len(data) - 1))
            self.assertEqual(data[-1], 1)
        with patch.object(config, "ROTATION", 0):
            data = raster.raster_commands(canvas)[2]
            self.assertEqual(data[0], 128)
            self.assertEqual(data[1:], bytes(len(data) - 1))

    def test_raster_and_cutter_feed_are_bounded(self):
        image = Image.new("RGB", (200, 2000), "black")
        canvas = raster.render("hello", image, sample_metadata())
        self.assertLessEqual(
            canvas.height + config.CUTTER_OFFSET, config.MAX_HEIGHT
        )
        commands = raster.raster_commands(canvas)
        self.assertEqual(commands[0], b"\x1b@\x1ba\x01")
        self.assert_stripes_match(canvas, commands)

    def assert_stripes_match(self, canvas, commands):
        headers, payloads = commands[1:-1:2], commands[2:-1:2]
        self.assertEqual(len(headers), len(payloads))
        heights = [int.from_bytes(header[6:8], "little") for header in headers]
        self.assertEqual(sum(heights), canvas.height + config.CUTTER_OFFSET)
        feed_size = config.CUTTER_OFFSET * (canvas.width // 8)
        self.assertEqual(b"".join(payloads)[-feed_size:], bytes(feed_size))
        for header, pixels, height in zip(headers, payloads, heights):
            self.assertEqual(header[:4], b"\x1dv0\x00")
            self.assertEqual(
                int.from_bytes(header[4:6], "little"), canvas.width // 8
            )
            self.assertLessEqual(height, 128)
            self.assertEqual(len(pixels), canvas.width // 8 * height)

    def test_stripes_include_a_partial_last_block(self):
        canvas = Image.new("1", (config.WIDTH, 257), 1)
        commands = raster.raster_commands(canvas)
        heights = [
            int.from_bytes(header[6:8], "little") for header in commands[1:-1:2]
        ]
        feed_heights = [
            min(128, config.CUTTER_OFFSET - top)
            for top in range(0, config.CUTTER_OFFSET, 128)
        ]
        self.assertEqual(heights, [128, 128, 1, *feed_heights])
        self.assert_stripes_match(canvas, commands)

    def test_receipt_ends_with_one_full_cut(self):
        for height in (1, 257):
            with self.subTest(height=height):
                canvas = Image.new("1", (config.WIDTH, height), 1)
                commands = raster.raster_commands(canvas)
                self.assertEqual(commands[-1], b"\x1dV\x00")
                self.assertEqual(commands.count(b"\x1dV\x00"), 1)
                self.assert_stripes_match(canvas, commands)

    def test_invalid_raster_is_rejected(self):
        height = config.MAX_HEIGHT - config.CUTTER_OFFSET + 1
        canvas = Image.new("1", (config.WIDTH, height), 1)
        with self.assertRaises(ValueError):
            raster.raster_commands(canvas)

    def test_busy_printer_is_closed_without_writing(self):
        with patch.object(raster.os, "open", return_value=42):
            with patch.object(raster.os, "close") as close:
                with patch.object(
                    raster.fcntl, "flock", side_effect=BlockingIOError
                ):
                    with self.assertRaises(raster.PrinterBusy):
                        with raster.printer_device():
                            self.fail("Busy printer must not be used")
            close.assert_called_once_with(42)

    def test_device_is_locked_before_striped_writes(self):
        canvas = Image.new("1", (config.WIDTH, 129), 1)
        commands = raster.raster_commands(canvas)
        with (
            patch.object(raster.os, "open", return_value=42),
            patch.object(raster.os, "close") as close,
            patch.object(raster.fcntl, "flock") as lock,
            patch.object(raster, "write_all") as write,
            patch.object(raster, "drain_printer") as drain,
        ):
            with raster.printer_device() as fd:
                lock.assert_called_once_with(
                    fd, raster.fcntl.LOCK_EX | raster.fcntl.LOCK_NB
                )
                raster.write_printer(fd, commands)
            write.assert_has_calls([call(fd, c) for c in commands])
            drain.assert_called_once_with(fd)
            close.assert_called_once_with(42)

    def test_oversized_text_is_rejected(self):
        with self.assertRaises(Problem):
            raster.render("a\n" * 2000, None, sample_metadata())

    def test_write_handles_partial_writes(self):
        output = []

        def partial_write(fd, data):
            output.append(data[:2])
            return min(2, len(data))

        with patch.object(raster.os, "write", side_effect=partial_write):
            with patch.object(
                raster.select, "select", return_value=([], [42], [])
            ):
                raster.write_all(42, b"abcde")
        self.assertEqual(b"".join(output), b"abcde")

    def test_missing_country_database_is_safe(self):
        with patch.object(config, "GEO_DB", "/nonexistent/geo.mmdb"):
            self.assertEqual(geo.location_for("1.1.1.1"), "Unknown")


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = web.Server(("127.0.0.1", 0), web.Handler)
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True
        )
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        web.STATE = PrintState()
        web.PRINTER_FAULTED = False
        device = patch.object(
            raster, "printer_device", return_value=nullcontext(42)
        )
        device.start()
        self.addCleanup(device.stop)
        enabled = patch.object(config, "PRINT_ENABLED", "1")
        enabled.start()
        self.addCleanup(enabled.stop)
        self.headers = {
            "Content-Type": "application/json",
            "Origin": config.ORIGIN,
        }

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_port, timeout=5
        )
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        result = (response.status, dict(response.getheaders()), response.read())
        conn.close()
        return result

    def preview(self, text, headers=None):
        body = json.dumps({"text": text, "image": ""})
        return self.request(
            "POST", "/api/preview", body, headers or self.headers
        )

    def post(self, text):
        status, _, body = self.preview(text)
        self.assertEqual(status, 200)
        token = json.loads(body)["token"]
        data = {"text": text, "image": "", "preview": token}
        return self.request(
            "POST", "/api/print", json.dumps(data), self.headers
        )

    def test_api_responses_have_security_headers(self):
        status, headers, _ = self.preview("hello")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertIn(
            "frame-ancestors 'none'", headers["Content-Security-Policy"]
        )

    def test_get_returns_json_not_found(self):
        for path in ("/", "/app.js", "/api/preview"):
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 404)
                self.assertEqual(headers["Content-Type"], "application/json")
                self.assertEqual(json.loads(body), {"error": "Not found."})

    def test_origin_and_print(self):
        headers = {"Content-Type": "application/json"}
        self.assertEqual(self.preview("hello", headers)[0], 403)
        with patch.object(raster, "write_printer") as printer:
            self.assertEqual(self.post("hello")[0], 200)
            self.assertEqual(printer.call_count, 1)
            self.assertEqual(self.post("hello")[0], 409)
        self.assertEqual(len(web.STATE.seen), 1)

    def test_cooldown_after_five_prints(self):
        with patch.object(raster, "write_printer") as printer:
            for index in range(5):
                self.assertEqual(self.post(f"message {index}")[0], 200)
            status, headers, _ = self.post("one too many")
            self.assertEqual(status, 429)
            self.assertIn("Retry-After", headers)
            self.assertEqual(printer.call_count, 5)

    def test_preview_shows_receipt_without_printing_or_reserving(self):
        self.headers["User-Agent"] = "Test Browser"
        with patch.object(
            geo, "location_for", return_value="City, Region, Earth"
        ):
            with patch.object(raster, "write_printer") as printer:
                status, headers, body = self.preview("hello")
                result = json.loads(body)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assert_preview_metadata(result["metadata"])
                printer.assert_not_called()
                self.assertFalse(web.STATE.seen)
                self.assertFalse(web.STATE.ip_state)

    def assert_preview_metadata(self, metadata):
        self.assertEqual(set(metadata), {"from", "location", "timestamp"})
        self.assertEqual(metadata["from"], "Anonymous")
        self.assertEqual(metadata["location"], "City, Region, Earth")
        self.assertNotIn("browser", metadata)
        timestamp = datetime.fromisoformat(metadata["timestamp"])
        self.assertEqual(timestamp.tzinfo, timezone.utc)
        age = datetime.now(timezone.utc) - timestamp
        self.assertLess(age, timedelta(seconds=5))

    def test_preview_pixels_match_printed_receipt(self):
        image = encoded_image(Image.new("RGB", (40, 30), "red"))
        data = {"text": "hello", "image": image, "from": "Zoë"}
        with patch.object(raster, "write_printer") as printer:
            _, _, body = self.request(
                "POST", "/api/preview", json.dumps(data), self.headers
            )
            result = json.loads(body)
            self.assertEqual(result["metadata"]["from"], "Zoë")
            data["preview"] = result["token"]
            self.request("POST", "/api/print", json.dumps(data), self.headers)
            expected = printable_preview(result["image"])
            commands = printer.call_args.args[1]
            pixels = b"".join(commands[2:-1:2])
            feed_size = config.CUTTER_OFFSET * config.WIDTH // 8
            self.assertEqual(pixels, expected + bytes(feed_size))
            self.assertEqual(commands[-1], b"\x1dV\x00")

    def test_changes_after_preview_cannot_be_printed(self):
        _, _, body = self.preview("hello")
        token = json.loads(body)["token"]
        data = {"text": "changed", "image": "", "preview": token}
        with patch.object(raster, "write_printer") as printer:
            status, _, _ = self.request(
                "POST", "/api/print", json.dumps(data), self.headers
            )
            self.assertEqual(status, 409)
            printer.assert_not_called()
            self.assertFalse(web.STATE.seen)

    def test_changed_metadata_requires_new_preview(self):
        with patch.object(geo, "location_for", return_value="First City"):
            _, _, body = self.preview("hello")
        token = json.loads(body)["token"]
        data = {"text": "hello", "image": "", "preview": token}
        with (
            patch.object(geo, "location_for", return_value="Second City"),
            patch.object(raster, "write_printer") as printer,
        ):
            status, _, _ = self.request(
                "POST", "/api/print", json.dumps(data), self.headers
            )
            self.assertEqual(status, 409)
            printer.assert_not_called()

    def test_changed_sender_requires_new_preview(self):
        data = {"text": "hello", "image": "", "from": "Alex"}
        status, _, body = self.request(
            "POST", "/api/preview", json.dumps(data), self.headers
        )
        self.assertEqual(status, 200)
        data.update(preview=json.loads(body)["token"])
        data["from"] = "Sam"
        with patch.object(raster, "write_printer") as printer:
            status, _, _ = self.request(
                "POST", "/api/print", json.dumps(data), self.headers
            )
            self.assertEqual(status, 409)
            printer.assert_not_called()

    def test_browser_change_does_not_invalidate_preview(self):
        self.headers["User-Agent"] = "First browser"
        _, _, body = self.preview("hello")
        token = json.loads(body)["token"]
        data = {"text": "hello", "image": "", "preview": token}
        self.headers["User-Agent"] = "Another browser"
        with patch.object(raster, "write_printer") as printer:
            status, _, _ = self.request(
                "POST", "/api/print", json.dumps(data), self.headers
            )
            self.assertEqual(status, 200)
            printer.assert_called_once()

    def test_tampering_with_preview_timestamp_is_rejected(self):
        _, _, body = self.preview("hello")
        token = json.loads(body)["token"]
        altered = "2000" + token[4:]
        data = {"text": "hello", "image": "", "preview": altered}
        with patch.object(raster, "write_printer") as printer:
            status, _, _ = self.request(
                "POST", "/api/print", json.dumps(data), self.headers
            )
            self.assertEqual(status, 409)
            printer.assert_not_called()

    def test_non_ascii_timestamp_is_rejected(self):
        token = "２０２６-01-01T00:00:00+00:00|" + "a" * 64
        data = {"text": "hello", "image": "", "preview": token}
        status, _, _ = self.request(
            "POST", "/api/print", json.dumps(data), self.headers
        )
        self.assertEqual(status, 400)

    def test_print_preserves_preview_timestamp_after_time_passes(self):
        with patch.object(web, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 1, 1, tzinfo=timezone.utc)
            _, _, body = self.preview("hello")
            clock.now.return_value += timedelta(days=1)
            token = json.loads(body)["token"]
            data = {"text": "hello", "image": "", "preview": token}
            with patch.object(raster, "write_printer") as printer:
                status, _, _ = self.request(
                    "POST", "/api/print", json.dumps(data), self.headers
                )
            self.assertEqual(status, 200)
            printer.assert_called_once()
            clock.now.assert_called_once()

    def test_print_without_preview_is_rejected(self):
        body = json.dumps({"text": "hello", "image": ""})
        status, _, _ = self.request("POST", "/api/print", body, self.headers)
        self.assertEqual(status, 400)

    def test_failure_disables_printing(self):
        with patch.object(raster, "write_printer", side_effect=OSError):
            self.assertEqual(self.post("one")[0], 503)
        self.assertTrue(web.PRINTER_FAULTED)
        web.STATE.ip_state.clear()
        with patch.object(raster, "write_printer") as printer:
            self.assertEqual(self.post("two")[0], 503)
            printer.assert_not_called()

    def test_drain_failure_disables_printing_after_reservation(self):
        with (
            patch.object(raster, "write_all"),
            patch.object(raster, "drain_printer", side_effect=OSError),
        ):
            self.assertEqual(self.post("one")[0], 503)
        self.assertTrue(web.PRINTER_FAULTED)
        self.assertEqual(len(web.STATE.seen), 1)

    def test_busy_printer_does_not_reserve_or_disable(self):
        with patch.object(
            raster, "printer_device", side_effect=raster.PrinterBusy
        ):
            self.assertEqual(self.post("one")[0], 503)
        self.assertFalse(web.PRINTER_FAULTED)
        self.assertFalse(web.STATE.seen)
        self.assertFalse(web.STATE.ip_state)

    def test_printing_can_be_disabled_before_reservation(self):
        with patch.object(config, "PRINT_ENABLED", "0"):
            with patch.object(raster, "write_printer") as printer:
                self.assertEqual(self.post("one")[0], 503)
                printer.assert_not_called()
        self.assertFalse(web.STATE.seen)
        self.assertFalse(web.STATE.ip_state)

    def test_only_trusted_proxy_can_supply_client_ip(self):
        handler = SimpleNamespace(
            client_address=("127.0.0.1", 1234), headers={"X-Real-IP": "8.8.8.8"}
        )
        with patch.object(config, "PROXY", ""):
            self.assertEqual(web.client_ip(handler), "127.0.0.1")
        with patch.object(config, "PROXY", "127.0.0.1"):
            self.assertEqual(web.client_ip(handler), "8.8.8.8")
            handler.headers["X-Real-IP"] = "8.8.8.8, 1.1.1.1"
            with self.assertRaises(Problem):
                web.client_ip(handler)


if __name__ == "__main__":
    unittest.main()
