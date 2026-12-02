import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from feedroom.media import MediaError, R2Media


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_fixture(width=1080, height=1350, marker=b""):
    """Build the small PNG header the first-party asset validator needs."""

    ihdr = struct.pack(">II", width, height) + b"\x08\x06\x00\x00\x00"
    return PNG_SIGNATURE + struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + marker


class R2MediaTests(unittest.TestCase):
    day = "2026-11-22"
    bucket = "fixture-bucket"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.client = Mock(spec=["put_object", "generate_presigned_url"])
        self.media = R2Media(self.client, self.bucket)

    def file(self, name, **options):
        path = self.root / name
        path.write_bytes(png_fixture(**options))
        return path

    def test_uploads_ordered_immutable_cards_and_returns_one_hour_urls(self):
        paths = (self.file("first.png", marker=b"first"), self.file("second.png", marker=b"second"))
        bodies = [path.read_bytes() for path in paths]
        keys = [f"threads/{self.day}/{index:02d}-{hashlib.sha256(body).hexdigest()}.png"
                for index, body in enumerate(bodies, 1)]
        urls = tuple(f"https://r2.example/{key}?expires=3600" for key in keys)
        self.client.generate_presigned_url.side_effect = urls
        self.assertEqual(self.media.upload(self.day, paths), urls)
        self.assertEqual(self.client.put_object.call_args_list, [
            call(Bucket=self.bucket, Key=key, Body=body, ContentType="image/png") for key, body in zip(keys, bodies)
        ])
        self.assertEqual(self.client.generate_presigned_url.call_args_list, [
            call("get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=3600) for key in keys
        ])

    def test_invalid_batch_fails_before_any_external_write(self):
        card = self.file("01.png")
        for day, paths in (
            ("2026-1-22", (card,)), ("2026-02-30", (card,)), (" 2026-11-22", (card,)),
            (self.day, ()), (self.day, (card,) * 7), (self.day, (self.file("wide.png", width=1441),)),
            (self.day, (card, self.file("02.jpg"))),
        ):
            with self.subTest(day=day, paths=paths), self.assertRaises(MediaError):
                self.media.upload(day, paths)
        self.client.put_object.assert_not_called()
        self.client.generate_presigned_url.assert_not_called()

    def test_sanitizes_client_errors_as_media_error(self):
        self.client.put_object.side_effect = RuntimeError("secret-access-key=fixture")
        with self.assertRaises(MediaError) as raised:
            self.media.upload(self.day, (self.file("01.png"),))
        self.assertNotIn("secret-access-key", str(raised.exception))
        self.client.generate_presigned_url.assert_not_called()


if __name__ == "__main__":
    unittest.main()
