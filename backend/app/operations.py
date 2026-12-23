import io
import warnings
from PIL import Image, ImageOps, UnidentifiedImageError
from .config import settings
from .product_specs import MAX_OUTPUT_BYTES

Image.MAX_IMAGE_PIXELS = settings.max_image_pixels

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
SUPPORTED = {"resize", "compress", "jpeg_to_png", "png_to_jpeg", "grayscale"}


class InvalidImage(ValueError):
    pass


class OutputBuffer(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_OUTPUT_BYTES:
            raise InvalidImage("Encoded image exceeds the 12 MiB output limit")
        return super().write(data)


def verified_format(source, max_pixels=None) -> str:
    limit = min(max_pixels or Image.MAX_IMAGE_PIXELS, Image.MAX_IMAGE_PIXELS)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source, formats=sorted(ALLOWED_FORMATS)) as image:
                if image.width * image.height > limit:
                    raise InvalidImage(f"Image exceeds the {limit:,} pixel processing limit")
                if image.format not in ALLOWED_FORMATS:
                    raise InvalidImage("Only JPEG, PNG, and WebP images are supported")
                image.verify()
                return image.format
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise InvalidImage(f"Image exceeds the {limit:,} pixel processing limit. Resize the source first.") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise InvalidImage("The uploaded file is not a valid or safely sized image") from exc


def process_image(source: bytes, operation: dict) -> tuple[bytes, str, str]:
    verified_format(io.BytesIO(source))
    image = Image.open(io.BytesIO(source))
    name = operation.get("name")
    if name not in SUPPORTED:
        raise InvalidImage("Unsupported image operation")
    output_format, options = image.format, {}
    image = ImageOps.exif_transpose(image)
    if name == "resize":
        width, height = operation.get("width"), operation.get("height")
        if not width and not height:
            raise InvalidImage("Resize requires width or height")
        if width and height:
            image.thumbnail((width, height), Image.Resampling.LANCZOS)
        elif width:
            image.thumbnail((width, max(1, round(image.height * width / image.width))), Image.Resampling.LANCZOS)
        else:
            image.thumbnail((max(1, round(image.width * height / image.height)), height), Image.Resampling.LANCZOS)
    elif name == "compress":
        image = image.convert("RGB") if image.mode not in ("RGB", "L") else image
        output_format = "JPEG"
        options = {"quality": operation.get("quality") or 75, "optimize": True}
    elif name == "jpeg_to_png":
        if output_format != "JPEG":
            raise InvalidImage("JPEG to PNG requires a JPEG input")
        output_format = "PNG"
    elif name == "png_to_jpeg":
        if output_format != "PNG":
            raise InvalidImage("PNG to JPEG requires a PNG input")
        output_format = "JPEG"
    elif name == "grayscale":
        if image.has_transparency_data:
            rgba = image.convert("RGBA")
            image = ImageOps.grayscale(rgba)
            image.putalpha(rgba.getchannel("A"))
            if output_format == "WEBP":
                image = image.convert("RGBA")
        else:
            image = ImageOps.grayscale(image)
    if output_format == "JPEG" and image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[output_format]
    mime = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}[output_format]
    output = OutputBuffer()
    image.save(output, format=output_format, **options)
    return output.getvalue(), extension, mime



