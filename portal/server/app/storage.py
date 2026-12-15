"""Хранилище файлов. Вложения лежат раздельно по уровням доступа: level1/ и level2/.

Сейчас — локальная папка (том Docker). Интерфейс рассчитан на замену S3-совместимым хранилищем.
"""

import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, UploadFile

from .settings import settings

CHUNK = 1024 * 1024


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, level: int, key: str) -> Path:
        base = (self.root / f"level{int(level)}").resolve()
        p = (base / key).resolve()
        if base not in p.parents:
            raise HTTPException(400, "bad key")
        return p

    @staticmethod
    def new_key(filename: str = "", ext: str | None = None) -> str:
        if ext is None:
            m = re.search(r"\.([A-Za-z0-9]{1,8})$", filename or "")
            ext = f".{m.group(1).lower()}" if m else ""
        d = datetime.now(timezone.utc)
        return f"{d:%Y}/{d:%m}/{uuid.uuid4().hex}{ext}"

    async def save_upload(self, level: int, upload: UploadFile, max_bytes: int) -> tuple[str, int]:
        key = self.new_key(upload.filename or "")
        path = self.path(level, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        try:
            with path.open("wb") as f:
                while chunk := await upload.read(CHUNK):
                    size += len(chunk)
                    if size > max_bytes:
                        raise HTTPException(413, f"Файл больше {max_bytes // CHUNK} МБ")
                    f.write(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return key, size

    def copy(self, level_from: int, key: str, level_to: int) -> str:
        new = self.new_key(key)
        dst = self.path(level_to, new)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.path(level_from, key), dst)
        return new

    def delete(self, level: int, key: str | None) -> None:
        if key:
            self.path(level, key).unlink(missing_ok=True)


storage = LocalStorage(settings.data_dir / "files")
