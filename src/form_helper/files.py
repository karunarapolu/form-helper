"""Photos and proofs are resized/re-encoded in memory with Pillow (nothing touches disk). Re-encoding also drops EXIF/location data."""
import io

from PIL import Image, ImageOps

MAX = 2 * 1024 * 1024  # the portal's limit for every upload (.jpg/.jpeg/.png/.pdf; the photo: .jpg/.jpeg only)
PHOTO_PX = (413, 531)  # 3.5 x 4.5 cm at 300 dpi: the portal states centimetres, not pixels


def _jpeg(img, limit):
    for scale in (1, .85, .7, .55, .4):
        frame = img if scale == 1 else img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
        for quality in (90, 80, 70, 60, 50, 40):
            out = io.BytesIO()
            frame.save(out, "JPEG", quality=quality, dpi=(300, 300))
            if out.tell() <= limit:
                return out.getvalue()
    raise ValueError("Could not make this image smaller than 2 MB.")


def prepare(blob, name, photo=False):
    """-> {name, mimeType, buffer} ready for Playwright's set_input_files."""
    if blob.startswith(b"%PDF-"):
        if photo:
            raise ValueError("The photo must be a JPG image, not a PDF.")
        if len(blob) > MAX:
            raise ValueError("This PDF is over 2 MB. Please compress it, or send a photo of the page instead.")
        return {"name": f"{name}.pdf", "mimeType": "application/pdf", "buffer": blob}
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(blob))).convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):
        raise ValueError("Please choose a photo (JPG or PNG) or a PDF.") from None
    page = Image.new("RGBA", img.size, "white")
    page.alpha_composite(img)
    img = page.convert("RGB")
    if photo:
        img = ImageOps.pad(img, PHOTO_PX, color="white")  # white background, face never cropped
    else:
        img.thumbnail((2400, 2400))
    return {"name": f"{name}.jpg", "mimeType": "image/jpeg", "buffer": _jpeg(img, MAX)}
