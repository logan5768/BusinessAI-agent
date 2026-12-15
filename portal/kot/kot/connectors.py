"""Коннекторы к документам компании. Настраиваются в домике: secrets/connectors.yaml.

  - type: folder            # папка с документами (сетевой диск, примонтированный в контейнер)
    name: Общие документы
    path: /company-docs
  - type: gdrive            # Google Диск через сервисный аккаунт (только чтение)
    name: Google Диск
    service_account: gdrive-service-account.json   # файл рядом, в secrets/
    folder_id: ""           # необязательно: искать только в этой папке

У каждого помощника свой файл: ключи второго уровня лежат только в домике второго уровня.
Новые источники (Microsoft 365, 1С и т. п.) добавляются классом с методами search и read.
"""

import base64
import json
import time
from pathlib import Path

import httpx
import yaml

from .extract import extract


class Connector:
    name = ""

    async def search(self, query: str, limit: int = 10) -> list[dict]:
        raise NotImplementedError

    async def read(self, doc_id: str) -> str:
        raise NotImplementedError


class FolderConnector(Connector):
    def __init__(self, name: str, path: str):
        self.name, self.root = name, Path(path)

    def _files(self):
        return (p for p in self.root.rglob("*") if p.is_file() and p.stat().st_size < 50 * 1024 * 1024)

    async def search(self, query: str, limit: int = 10) -> list[dict]:
        words = [w.casefold() for w in query.split() if len(w) > 1]
        out = []
        for p in self._files():
            rel = str(p.relative_to(self.root))
            score = sum(rel.casefold().count(w) * 3 for w in words)
            text = ""
            if p.suffix.lower() in (".txt", ".md", ".csv", ".docx", ".xlsx", ".pptx", ".pdf"):
                text = extract(p.name, p.read_bytes())
                score += sum(text.casefold().count(w) for w in words)
            if score:
                out.append({"id": rel, "title": rel, "snippet": text[:200].replace("\n", " "), "score": score})
        return sorted(out, key=lambda x: -x["score"])[:limit]

    async def read(self, doc_id: str) -> str:
        p = (self.root / doc_id).resolve()
        if self.root.resolve() not in p.parents or not p.is_file():
            raise FileNotFoundError(doc_id)
        return extract(p.name, p.read_bytes()) or "(текст из файла не извлекается)"


class GoogleDriveConnector(Connector):
    """Google Drive v3 через сервисный аккаунт (JWT RS256), права drive.readonly."""

    SCOPE = "https://www.googleapis.com/auth/drive.readonly"
    API = "https://www.googleapis.com/drive/v3"

    def __init__(self, name: str, account: dict, folder_id: str = "", transport=None):
        self.name, self.account, self.folder_id = name, account, folder_id
        self._token: tuple[str, float] | None = None
        self.http = httpx.AsyncClient(timeout=30, transport=transport)

    def _jwt(self) -> str:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        def b64(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
        now = int(time.time())
        head = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        claims = b64(json.dumps({"iss": self.account["client_email"], "scope": self.SCOPE,
                                 "aud": self.account.get("token_uri", "https://oauth2.googleapis.com/token"),
                                 "iat": now, "exp": now + 3600}).encode())
        key = serialization.load_pem_private_key(self.account["private_key"].encode(), password=None)
        sig = key.sign(f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{claims}.{b64(sig)}"

    async def _auth(self) -> dict:
        if not self._token or self._token[1] < time.time() + 60:
            r = await self.http.post(self.account.get("token_uri", "https://oauth2.googleapis.com/token"), data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": self._jwt()})
            r.raise_for_status()
            data = r.json()
            self._token = (data["access_token"], time.time() + int(data.get("expires_in", 3600)))
        return {"Authorization": f"Bearer {self._token[0]}"}

    async def search(self, query: str, limit: int = 10) -> list[dict]:
        safe = query.replace("\\", " ").replace("'", " ")
        q = f"fullText contains '{safe}' and trashed = false"
        if self.folder_id:
            q += f" and '{self.folder_id}' in parents"
        r = await self.http.get(f"{self.API}/files", headers=await self._auth(), params={
            "q": q, "pageSize": limit, "fields": "files(id,name,mimeType,modifiedTime)"})
        r.raise_for_status()
        return [{"id": f["id"], "title": f["name"], "snippet": f"изменён {f.get('modifiedTime', '')[:10]}"}
                for f in r.json().get("files", [])]

    async def read(self, doc_id: str) -> str:
        headers = await self._auth()
        meta = (await self.http.get(f"{self.API}/files/{doc_id}", headers=headers,
                                    params={"fields": "name,mimeType"})).json()
        mime = meta.get("mimeType", "")
        if mime.startswith("application/vnd.google-apps."):
            export = "text/csv" if mime.endswith("spreadsheet") else "text/plain"
            r = await self.http.get(f"{self.API}/files/{doc_id}/export", headers=headers, params={"mimeType": export})
            r.raise_for_status()
            return r.text[:200_000]
        r = await self.http.get(f"{self.API}/files/{doc_id}", headers=headers, params={"alt": "media"})
        r.raise_for_status()
        return extract(meta.get("name", "file"), r.content) or "(текст из файла не извлекается)"


def load(secrets: Path) -> dict[str, Connector]:
    cfg = secrets / "connectors.yaml"
    if not cfg.exists():
        return {}
    out: dict[str, Connector] = {}
    for item in yaml.safe_load(cfg.read_text(encoding="utf-8")) or []:
        kind, name = item.get("type"), item.get("name") or item.get("type")
        if kind == "folder":
            out[name] = FolderConnector(name, item["path"])
        elif kind == "gdrive":
            account = json.loads((secrets / item["service_account"]).read_text(encoding="utf-8"))
            out[name] = GoogleDriveConnector(name, account, item.get("folder_id", ""))
    return out
