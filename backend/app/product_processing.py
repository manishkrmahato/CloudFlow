import io
from time import monotonic

from PIL import Image, ImageOps, JpegImagePlugin

from .operations import InvalidImage, OutputBuffer, process_image, verified_format
from .product_specs import MAX_ADVANCED_PIXELS

PROCESSING_VERSION = "6.3"
MAX_REDUCED_JPEG_PIXELS = 24_000_000
MAX_DRAFT_PIXELS = 4_000_000
OUTPUT_TYPES = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"), "WEBP": ("webp", "image/webp")}
CONTAINER_FLOORS = {"JPEG": 4, "PNG": 57, "WEBP": 20}


def check_deadline(deadline):
    if monotonic() >= deadline:
        raise InvalidImage("Processing exceeded the optimization time budget")


def reduced_jpeg_size(image, options):
    limit = min(MAX_ADVANCED_PIXELS, Image.MAX_IMAGE_PIXELS)
    if image.width * image.height <= limit:
        return None
    if image.width * image.height > MAX_REDUCED_JPEG_PIXELS or max(image.size) > 12_000:
        raise InvalidImage("Smart Fit supports JPEG sources up to 24 megapixels and 12,000 pixels per side. Resize the source first.")
    if image.info.get("progressive") or image.mode not in ("RGB", "L"):
        raise InvalidImage("For large Smart Fit inputs, export a non-progressive RGB or grayscale JPEG.")
    width, height = image.size
    rotated = image.getexif().get(274) in (5, 6, 7, 8)
    if rotated:
        width, height = height, width
    scale = min(1, options["width"] / width, options["height"] / height)
    size = max(1, round(width * scale)), max(1, round(height * scale))
    image.draft(image.mode, size[::-1] if rotated else size)
    if image.width * image.height > min(MAX_DRAFT_PIXELS, limit):
        raise InvalidImage("Choose smaller output dimensions to downsample this JPEG safely.")
    return size


def is_contain_jpeg(source, options):
    if options["name"] != "smart_fit" or options.get("fit", "contain") != "contain":
        return False
    signature = source.read(3)
    source.seek(0)
    return signature == b"\xff\xd8\xff"


def verified_product_format(source, options):
    if not is_contain_jpeg(source, options):
        return verified_format(source, MAX_ADVANCED_PIXELS)
    try:
        # The JPEG parser reads headers here. The explicit pixel cap precedes decoding.
        with JpegImagePlugin.JpegImageFile(source) as image:
            reduced_jpeg_size(image, options)
            image.verify()
    except InvalidImage:
        raise
    except (OSError, SyntaxError, ValueError) as exc:
        raise InvalidImage("The uploaded file is not a valid JPEG image") from exc
    return "JPEG"


def optimize(source, options, deadline):
    fmt = options["format"].upper()
    target = options.get("target_bytes")
    if target is not None and target < CONTAINER_FLOORS[fmt]:
        raise InvalidImage(f"Could not meet the {target}-byte target. {fmt} requires at least "
                           f"{CONTAINER_FLOORS[fmt]} bytes for mandatory container structure alone.")
    stream = io.BytesIO(source)
    reduced_jpeg = is_contain_jpeg(stream, options)
    with (JpegImagePlugin.JpegImageFile(stream) if reduced_jpeg else Image.open(stream)) as original:
        reduced_size = reduced_jpeg_size(original, options) if reduced_jpeg else None
        image = ImageOps.exif_transpose(original)
        if fmt != "JPEG" and image.has_transparency_data and image.mode != "RGBA":
            image = image.convert("RGBA")
        if reduced_size is not None:
            if image.size != reduced_size:
                image = image.resize(reduced_size, Image.Resampling.LANCZOS)
        elif options.get("width") and options.get("height"):
            bounds = options["width"], options["height"]
            fit = options.get("fit", "contain")
            if fit != "contain" and bounds[0] * bounds[1] > min(MAX_ADVANCED_PIXELS, Image.MAX_IMAGE_PIXELS):
                raise InvalidImage("Exact output dimensions exceed the configured pixel limit")
            if fit == "crop":
                if image.width < bounds[0] or image.height < bounds[1]:
                    raise InvalidImage("Exact crop would require upscaling the original image")
                image = ImageOps.fit(image, bounds, Image.Resampling.LANCZOS)
            else:
                image.thumbnail(bounds, Image.Resampling.LANCZOS)
                if fit == "pad":
                    canvas = Image.new("RGB" if fmt == "JPEG" else "RGBA", bounds,
                                       "white" if fmt == "JPEG" else (0, 0, 0, 0))
                    layer = image.convert("RGBA")
                    origin = (bounds[0] - layer.width) // 2, (bounds[1] - layer.height) // 2
                    if fmt == "JPEG":
                        canvas.paste(layer, origin, layer.getchannel("A"))
                    else:
                        canvas.paste(layer, origin)
                    image = canvas
        if fmt == "JPEG" and image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        elif fmt == "WEBP" and image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGB")
        elif fmt == "PNG" and image.mode == "CMYK":
            image = image.convert("RGB")
        image.info.clear()
        dimensions = image.size
        quality = options["quality"]
        minimum = options["min_quality"]
        qualities = [quality]
        if target and fmt != "PNG":
            qualities = sorted({quality - (quality - minimum) * i // 5 for i in range(6)}, reverse=True)
        smallest = None
        for candidate in qualities:
            check_deadline(deadline)
            output = OutputBuffer()
            kwargs = {"quality": candidate} if fmt != "PNG" else {}
            try:
                image.save(output, format=fmt, **kwargs)
            except InvalidImage:
                if target is None:
                    raise
                continue
            check_deadline(deadline)
            size = output.tell()
            if target is None or size <= target:
                return output.getvalue(), fmt, dimensions, candidate if fmt != "PNG" else None
            smallest = size if smallest is None else min(smallest, size)
    detail = f" Smallest sampled result: {smallest} bytes." if smallest is not None else ""
    raise InvalidImage(f"Could not meet the {target}-byte target with the bounded encoder search."
                       f"{detail} Other encodings may fit.")


def process_product(source, options):
    deadline = monotonic() + 30
    verified_product_format(io.BytesIO(source), options)
    if options["name"] == "workflow":
        for step in options["steps"]:
            check_deadline(deadline)
            source, _, _ = process_image(source, step)
        check_deadline(deadline)
        metadata = encoded_metadata(source)
        fmt = metadata["format"].upper()
        extension, mime = OUTPUT_TYPES[fmt]
        return source, extension, mime, metadata
    else:
        data, fmt, dimensions, quality = optimize(source, options, deadline)
    extension, mime = OUTPUT_TYPES[fmt]
    return data, extension, mime, {
        "bytes": len(data), "format": fmt.lower(), "width": dimensions[0],
        "height": dimensions[1], "quality": quality,
    }


def encoded_metadata(data):
    with Image.open(io.BytesIO(data)) as image:
        return {"bytes": len(data), "format": image.format.lower(), "width": image.width,
                "height": image.height, "quality": None}
