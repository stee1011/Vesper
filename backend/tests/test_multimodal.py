import base64
import unittest

from pydantic import ValidationError

from app.core.multimodal import build_multimodal_content
from app.schemas.schemas import ImageAttachmentCreate, MessageCreate


def image_data_url(content: bytes, media_type: str = "image/png") -> str:
    return f"data:{media_type};base64,{base64.b64encode(content).decode('ascii')}"


class ImageAttachmentSchemaTests(unittest.TestCase):
    def test_accepts_valid_image_only_message(self):
        image = ImageAttachmentCreate(
            name="diagram.png",
            media_type="image/png",
            data_url=image_data_url(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24),
        )

        message = MessageCreate(content="", attachments=[image])

        self.assertEqual(message.attachments[0].name, "diagram.png")

    def test_rejects_mime_mismatch_and_invalid_base64(self):
        with self.assertRaises(ValidationError):
            ImageAttachmentCreate(
                name="wrong.png",
                media_type="image/png",
                data_url=image_data_url(b"\xff\xd8\xffjpeg", "image/jpeg"),
            )

        with self.assertRaises(ValidationError):
            ImageAttachmentCreate(
                name="bad.png",
                media_type="image/png",
                data_url="data:image/png;base64,not-base64!",
            )

    def test_rejects_empty_message_without_images(self):
        with self.assertRaises(ValidationError):
            MessageCreate(content="  ")

    def test_rejects_too_many_images(self):
        image = ImageAttachmentCreate(
            name="diagram.png",
            media_type="image/png",
            data_url=image_data_url(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24),
        )

        with self.assertRaises(ValidationError):
            MessageCreate(content="Describe these", attachments=[image] * 5)


class MultimodalPayloadTests(unittest.TestCase):
    def test_builds_openai_compatible_image_content(self):
        data_url = image_data_url(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)

        content = build_multimodal_content("Describe this", [data_url])

        self.assertEqual(content, [
            {"type": "text", "text": "Describe this"},
            {"type": "image_url", "image_url": {"url": data_url, "detail": "auto"}},
        ])

    def test_preserves_text_only_message_shape(self):
        self.assertEqual(build_multimodal_content("Hello", []), "Hello")


if __name__ == "__main__":
    unittest.main()
