"""Responses input parts and their encoded sizes."""

import base64
import json


def text_part(text: str) -> dict[str, str]:
    return {"type": "input_text", "text": text}


def _image_part(url: str, detail: str) -> dict[str, str]:
    return {"type": "input_image", "image_url": url, "detail": detail}


def image_part(data: bytes, mime_type: str, detail: str) -> dict[str, str]:
    encoded = base64.b64encode(data).decode("ascii")
    return _image_part(f"data:{mime_type};base64,{encoded}", detail)


def image_capacity(size: int, mime_type: str, detail: str) -> tuple[dict[str, str], int]:
    """Return the image framing and unescaped URL length without encoding the image."""
    return _image_part("", detail), len(f"data:{mime_type};base64,") + 4 * ((size + 2) // 3)


def user_message(content: list[dict]) -> list[dict]:
    return [{"role": "user", "content": content}]


def structured_output(name: str, schema: dict) -> dict:
    return {"format": {"type": "json_schema", "name": name, "strict": True, "schema": schema}}


def structured_image_request(
    model: str,
    effort: str,
    instructions: str,
    images: list[tuple[bytes, str]],
    detail: str,
    schema_name: str,
    schema: dict,
    max_output_tokens: int,
) -> dict:
    # Preserve the established image member order used by the SDK.
    image_parts = [image_part(data, mime_type, detail) for data, mime_type in images]
    content = [{key: part[key] for key in ("type", "detail", "image_url")} for part in image_parts]
    return {
        "model": model,
        "instructions": instructions,
        "input": user_message(content),
        "text": structured_output(schema_name, schema),
        "reasoning": {"effort": effort},
        "max_output_tokens": max_output_tokens,
        "store": False,
    }


def structured_image_request_bytes(body: dict) -> int:
    # Preserve the classification SDK request size convention used for admission.
    return len(json.dumps(body, ensure_ascii=True).encode("ascii"))
