"""Клиент API портала для помощника (/api/worker/*). Все права проверяет сервер по токену."""

from typing import Any

import httpx


class PortalError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"{status}: {detail}")
        self.status, self.detail = status, detail


class Portal:
    def __init__(self, base_url: str, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self.http = httpx.AsyncClient(base_url=base_url, headers={"Authorization": f"Bearer {token}"},
                                      timeout=httpx.Timeout(70, connect=10), transport=transport)

    async def close(self) -> None:
        await self.http.aclose()

    async def _call(self, method: str, url: str, **kw) -> Any:
        r = await self.http.request(method, url, **kw)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise PortalError(r.status_code, str(detail))
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r.content

    # задачи
    async def tasks(self, timeout: float = 25) -> list[dict]:
        return await self._call("GET", "/api/worker/tasks", params={"timeout": timeout})

    async def done(self, task_id: int) -> None:
        await self._call("POST", f"/api/worker/tasks/{task_id}/done")

    async def info(self) -> dict:
        return await self._call("GET", "/api/worker/info")

    # чтение
    async def topics(self) -> list[dict]:
        return await self._call("GET", "/api/worker/topics")

    async def messages(self, chat_id: int, topic_id: int | None = None, limit: int = 50) -> list[dict]:
        params = {"chat_id": chat_id, "limit": limit, **({"topic_id": topic_id} if topic_id else {})}
        return await self._call("GET", "/api/worker/messages", params=params)

    async def search(self, q: str, limit: int = 30) -> list[dict]:
        return await self._call("GET", "/api/worker/search", params={"q": q, "limit": limit})

    async def events(self, user_id: int, days: int = 60) -> list[dict]:
        return await self._call("GET", "/api/worker/events", params={"user_id": user_id, "days": days})

    async def employees(self) -> list[dict]:
        return await self._call("GET", "/api/worker/employees")

    async def file(self, attachment_id: int) -> bytes:
        return await self._call("GET", f"/api/worker/files/{attachment_id}")

    # действия
    async def post(self, chat_id: int, text: str, topic_id: int | None = None, reply_to_id: int | None = None,
                   buttons: list | None = None) -> int:
        r = await self._call("POST", "/api/worker/messages", json={
            "chat_id": chat_id, "topic_id": topic_id, "text": text, "reply_to_id": reply_to_id, "buttons": buttons})
        return r["id"]

    async def send_file(self, chat_id: int, topic_id: int | None, filename: str, data: bytes, mime: str,
                        text: str = "", reply_to_id: int | None = None) -> int:
        """Файл в чат (документ, который помощник сделал по просьбе)."""
        form = {"chat_id": str(chat_id), "text": text}
        if topic_id:
            form["topic_id"] = str(topic_id)
        if reply_to_id:
            form["reply_to_id"] = str(reply_to_id)
        r = await self._call("POST", "/api/worker/media", data=form, files={"file": (filename, data, mime)})
        return r["id"]

    async def edit(self, message_id: int, text: str | None = None, buttons: list | None = None,
                   clear_buttons: bool = False) -> None:
        await self._call("PATCH", f"/api/worker/messages/{message_id}",
                         json={"text": text, "buttons": buttons, "clear_buttons": clear_buttons})

    async def create_event(self, requester_id: int, chat_id: int, title: str, starts_at: str, **fields) -> dict:
        return await self._call("POST", "/api/worker/events", json={
            "requester_id": requester_id, "chat_id": chat_id, "title": title, "starts_at": starts_at, **fields})

    async def send_dm(self, requester_id: int, to_user_id: int, text: str, basis: dict | None = None) -> dict:
        return await self._call("POST", "/api/worker/dm", json={"requester_id": requester_id, "to_user_id": to_user_id,
                                                                "text": text, "basis": basis})

    async def undo_dm(self, message_id: int, requester_id: int) -> None:
        await self._call("DELETE", f"/api/worker/dm/{message_id}", params={"requester_id": requester_id})

    async def undo_event(self, event_id: int, requester_id: int) -> None:
        await self._call("DELETE", f"/api/worker/events/{event_id}", params={"requester_id": requester_id})

    async def add_reminder(self, requester_id: int, text: str, due_at: str) -> dict:
        return await self._call("POST", "/api/worker/reminders",
                                json={"requester_id": requester_id, "text": text, "due_at": due_at})

    async def reminders(self, user_id: int) -> list[dict]:
        return await self._call("GET", "/api/worker/reminders", params={"user_id": user_id})

    async def cancel_reminder(self, reminder_id: int, user_id: int) -> None:
        await self._call("DELETE", f"/api/worker/reminders/{reminder_id}", params={"user_id": user_id})

    async def offer(self, message_id: int, question: str, text: str, target_ids: list[int], any_of: bool,
                    on_online: bool, due_at: str | None) -> None:
        await self._call("POST", "/api/worker/offers", json={
            "message_id": message_id, "question": question, "text": text, "target_ids": target_ids,
            "any_of": any_of, "on_online": on_online, "due_at": due_at})

    async def cancel_linked(self, reminder_id: int, note: str) -> None:
        await self._call("POST", f"/api/worker/reminders/{reminder_id}/cancel", json={"note": note})

    async def change_linked(self, reminder_id: int, note: str, text: str | None = None, due_at: str | None = None,
                            on_online: bool | None = None) -> None:
        await self._call("PATCH", f"/api/worker/reminders/{reminder_id}",
                         json={"note": note, "text": text, "due_at": due_at, "on_online": on_online})

    async def restore_reminder(self, reminder_id: int, requester_id: int) -> None:
        await self._call("POST", f"/api/worker/reminders/{reminder_id}/restore", json={"requester_id": requester_id})

    async def hint(self, message_id: int, text: str) -> None:
        await self._call("POST", "/api/worker/hints", json={"message_id": message_id, "text": text})

    async def delete(self, message_id: int) -> None:
        try:
            await self._call("DELETE", f"/api/worker/messages/{message_id}")
        except PortalError as e:
            if e.status != 404:
                raise

    async def poll(self, chat_id: int, topic_id: int | None, question: str, options: list[str],
                   anonymous: bool = False, multiple: bool = False) -> int:
        r = await self._call("POST", "/api/worker/polls", json={
            "chat_id": chat_id, "topic_id": topic_id, "question": question, "options": options,
            "anonymous": anonymous, "multiple": multiple})
        return r["id"]

    async def typing(self, chat_id: int, topic_id: int | None) -> None:
        await self._call("POST", "/api/worker/typing", json={"chat_id": chat_id, "topic_id": topic_id})

    async def create_group(self, requester_id: int, title: str, level: int, icon: str | None = None) -> dict:
        return await self._call("POST", "/api/worker/groups",
                                json={"requester_id": requester_id, "title": title, "level": level, "icon": icon})

    async def find_emoji(self, query: str) -> list[dict]:
        return await self._call("GET", "/api/worker/emoji", params={"q": query})

    async def create_topic(self, requester_id: int, chat_id: int, title: str, **rules) -> dict:
        return await self._call("POST", "/api/worker/topics",
                                json={"requester_id": requester_id, "chat_id": chat_id, "title": title, **rules})
