"""Responses input parts and their encoded sizes."""

import base64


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


def structured_response_body(
    model: str,
    effort: str,
    instructions: str,
    images: list[dict],
    schema_name: str,
    schema: dict,
    max_output_tokens: int,
) -> dict:
    # Preserve the established image member order used by the SDK.
    content = [{key: part[key] for key in ("type", "detail", "image_url")} for part in images]
    return {
        "model": model,
        "instructions": instructions,
        "input": user_message(content),
        "text": {
            "format": {
                "type": "json_schema",
                "name": schema_name,
                "strict": True,
                "schema": schema,
            }
        },
        "reasoning": {"effort": effort},
        "max_output_tokens": max_output_tokens,
        "store": False,
    }
