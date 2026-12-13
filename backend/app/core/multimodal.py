from collections.abc import Sequence


def build_multimodal_content(text: str, image_data_urls: Sequence[str]) -> str | list[dict[str, object]]:
    if not image_data_urls:
        return text

    content: list[dict[str, object]] = []
    if text:
        content.append({"type": "text", "text": text})
    content.extend(
        {"type": "image_url", "image_url": {"url": data_url, "detail": "auto"}}
        for data_url in image_data_urls
    )
    return content
