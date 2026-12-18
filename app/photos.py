"""Normalize one small report image before opening the write transaction."""

from io import BytesIO

from PIL import Image, ImageOps

from .ticket_service import TicketError


def normalize(upload):
    if not upload or not upload.filename:
        return None
    data = upload.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise TicketError("图片不能超过 2 MiB。")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as img:
            if img.width * img.height > 16_000_000 or getattr(img, "is_animated", False):
                raise TicketError("仅支持 1600 万像素以内的静态图片。")
            img.thumbnail((1600, 1600))
            clean = ImageOps.exif_transpose(img).convert("RGB")
            clean.info.clear()
            out = BytesIO()
            clean.save(out, "JPEG", quality=85)
            return out.getvalue()
    except TicketError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError, OverflowError) as exc:
        raise TicketError("请上传有效的 JPEG 或 PNG 图片。") from exc
