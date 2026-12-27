"""Image reading and writing that works for every file name.

OpenCV's imread/imwrite cannot open paths with characters outside the Windows code page (accents, Japanese, emoji...):
they fail silently, so such photos looked faceless. Doing the file access in Python avoids that."""
import os
import subprocess
import tempfile

import cv2
import numpy as np


def read_image(path):
    """BGR image with the EXIF rotation applied, like cv2.imread; None if it can't be read or decoded."""
    try:
        data = np.fromfile(path, dtype=np.uint8)
        if not data.size:
            return None
        image = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if image is None and data[:2].tobytes() == b"\xff\xd8":
            # A JPEG that was cut off, e.g. by an interrupted copy: imread shows the part that is there, but imdecode
            # refuses it unless the end marker is present.
            image = cv2.imdecode(np.append(data, np.frombuffer(b"\xff\xd9", np.uint8)), cv2.IMREAD_COLOR)
        return image
    except (OSError, cv2.error):
        return None


def write_image(path, image) -> bool:
    try:
        ok, data = cv2.imencode(os.path.splitext(path)[1] or ".jpg", image)
        if ok:
            data.tofile(path)
        return bool(ok)
    except (OSError, cv2.error):
        return False


HEIC_EXTENSIONS = (".heic", ".heif")          # what iPhones save by default


def heic_to_jpeg(source):
    """The HEIC photo in the open file `source` as an open JPEG file, the right way up. Browsers and OpenCV can't read
    HEIC, so Cove stores the JPEG. Raises ValueError if it can't be converted."""
    import imageio_ffmpeg
    with tempfile.TemporaryDirectory(prefix="cove-heic-") as folder:
        original, converted = os.path.join(folder, "in.heic"), os.path.join(folder, "out.bmp")
        with open(original, "wb") as out:
            while chunk := source.read(1 << 20):
                out.write(chunk)
        try:
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-f", "mov", "-i", original,
                            "-map_metadata", "-1", "-frames:v", "1", "-pix_fmt", "bgr24", "-update", "1", converted],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            raise ValueError("this HEIC photo could not be converted") from exc
        # Through RGB, not straight to JPEG: that way ffmpeg applies the colour matrix the photo is labelled with.
        image = read_image(converted)
    if image is None:
        raise ValueError("this HEIC photo could not be converted")
    return _as_jpeg(image)


def _as_jpeg(image):
    result = tempfile.SpooledTemporaryFile(max_size=32 << 20)
    result.write(cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())
    result.seek(0)
    return result


OTHER_EXTENSIONS = (".webp", ".bmp", ".gif", ".tif", ".tiff")


def photo_to_jpeg(source):
    """A WebP, BMP, GIF (its first picture) or TIFF photo as an open JPEG file, the right way up and with transparent
    parts white. Raises ValueError if it can't be read."""
    from PIL import Image, ImageOps
    try:
        with Image.open(source) as photo:
            photo = ImageOps.exif_transpose(photo)
            if photo.mode.startswith(("I", "F")):          # 16-bit or more per pixel: PIL would clip it to white
                values = np.asarray(photo, dtype=np.float32)
                scale = 255 / 65535 if photo.mode != "F" else 255 / max(float(values.max()), 1e-9)
                return _as_jpeg((values * scale).clip(0, 255).astype(np.uint8))
            photo = photo.convert("RGBA")
            page = Image.new("RGBA", photo.size, "white")
            page.alpha_composite(photo)
            return _as_jpeg(cv2.cvtColor(np.asarray(page.convert("RGB")), cv2.COLOR_RGB2BGR))
    except (OSError, ValueError, SyntaxError, cv2.error, Image.DecompressionBombError) as exc:
        raise ValueError("the file is damaged or not a photo") from exc
