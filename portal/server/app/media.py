"""Приём вложений: тип, размеры, миниатюры фото, обложка и длительность видео."""

import asyncio
import json
import logging
import mimetypes
import shutil

from fastapi import UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

from .models import Attachment
from .settings import settings
from .storage import storage

log = logging.getLogger(__name__)

THUMB = 480
MAX_FILES = 10
Image.MAX_IMAGE_PIXELS = 80_000_000  # защита от «бомб» с огромным разрешением


def max_bytes() -> int:
    return settings.max_upload_mb * 1024 * 1024


def guess_kind(mime: str, voice: bool) -> str:
    if voice and (mime.startswith("audio/") or mime in ("video/webm", "video/mp4")):
        return "voice"
    if mime.startswith("image/") and mime not in ("image/svg+xml",):
        return "photo"
    if mime.startswith("video/"):
        return "video"
    return "file"


def _photo(att: Attachment) -> None:
    src = storage.path(att.level, att.key)
    try:
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im)
            att.width, att.height = im.size
            im.thumbnail((THUMB, THUMB))
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            att.thumb_key = storage.new_key(ext=".jpg")
            dst = storage.path(att.level, att.thumb_key)
            dst.parent.mkdir(parents=True, exist_ok=True)
            im.save(dst, "JPEG", quality=82)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        log.info("not an image, keep as file: %s (%s)", att.filename, e)
        att.kind = "file"


async def _run(*args: str) -> bytes | None:
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 60)
    except asyncio.TimeoutError:
        proc.kill()
        return None
    return out if proc.returncode == 0 else None


async def _video(att: Attachment) -> None:
    """Длительность, размеры и обложка — если в образе есть ffmpeg."""
    if not (shutil.which("ffprobe") and shutil.which("ffmpeg")):
        return
    src = str(storage.path(att.level, att.key))
    out = await _run("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                     "stream=width,height:format=duration", "-of", "json", src)
    if out:
        try:
            data = json.loads(out)
            stream = (data.get("streams") or [{}])[0]
            att.width, att.height = stream.get("width"), stream.get("height")
            att.duration = float(data.get("format", {}).get("duration") or 0) or None
        except (ValueError, TypeError):
            pass
    if att.kind == "video":
        key = storage.new_key(ext=".jpg")
        dst = storage.path(att.level, key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if await _run("ffmpeg", "-v", "error", "-y", "-ss", "0.5", "-i", src, "-frames:v", "1",
                      "-vf", f"scale='min({THUMB},iw)':-2", str(dst)) is not None and dst.exists():
            att.thumb_key = key


async def accept(upload: UploadFile, level: int, uploader_id: int, voice: bool = False,
                 duration: float | None = None, position: int = 0) -> Attachment:
    filename = (upload.filename or "file")[-255:]
    mime = upload.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    key, size = await storage.save_upload(level, upload, max_bytes())
    att = Attachment(uploader_id=uploader_id, level=level, kind=guess_kind(mime, voice), filename=filename,
                     mime=mime[:120], size=size, key=key, duration=duration, position=position)
    if att.kind == "photo":
        await asyncio.to_thread(_photo, att)
    elif att.kind in ("video", "voice"):
        await _video(att)
        if duration and not att.duration:
            att.duration = duration
    return att


def attachment_payload(a: Attachment) -> dict:
    return {"id": a.id, "kind": a.kind, "filename": a.filename, "mime": a.mime, "size": a.size,
            "width": a.width, "height": a.height, "duration": a.duration,
            "url": f"/api/files/{a.id}", "thumb_url": f"/api/files/{a.id}?thumb=1" if a.thumb_key else None}
