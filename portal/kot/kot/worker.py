"""Работа помощника: берёт задачи у портала и отвечает.

  task   — новая задача: «⏳ думает…» → ответ с кнопками «Дополнить запрос / Полезно / Не полезно»,
           черновики постов, опросов, групп и топиков — отдельными сообщениями с кнопками
           «Отправить / Изменить / Отмена»; уточнение к ответу или черновику — тоже задача;
  button — нажатие кнопки под сообщением помощника (действует только автор запроса);
  hint   — вопрос коллеги в обычном топике: короткая подсказка маленьким окошком под вопросом,
           только если ответ точно есть в переписке или документах (иначе молчит);
  file   — новый файл из чатов своего уровня: копия в домик и индекс для поиска.
"""

import asyncio
import json
import re
import logging
import uuid
from contextlib import suppress
from datetime import datetime

from . import engines, prompts
from .house import DIGEST_DAYS, House
from .portal import Portal, PortalError
from .tools import Ctx

log = logging.getLogger("kot")
MAX_LEN = 7900
HINT_LEN = 400
HINT_SOFT = 220   # подсказка — для маленького окошка: первый абзац, целые предложения


def short_hint(text: str, soft: int = HINT_SOFT) -> str:
    first = text.strip().split("\n\n", 1)[0].strip()
    out = ""
    for part in re.split(r"(?<=[.!?…])\s+", first):
        if out and len(out) + len(part) + 1 > soft:
            break
        out = f"{out} {part}".strip()
    return out[:HINT_LEN]
SKIP = "ПРОПУСК"
TAKE = "ВЗЯТЬ"    # «обращаются ко мне» — ответить полноценно, а не подсказкой
DIGEST_HOUR = 3   # полная сводка — после 3:00 по местному времени
DIGEST_EVERY = 10 # днём — пересказ топика обновляется, когда набралось столько новых сообщений
ATTACH_TEXT = 15000


def answer_buttons(answer_id: int) -> list:
    # уточнить запрос — просто следующим сообщением; кнопки — только оценка
    return [[{"text": "👍", "data": f"ok:{answer_id}"}, {"text": "👎", "data": f"bad:{answer_id}"}]]


def done_line(kind: str, b: dict) -> str:
    """Строка о выполненном действии под ответом помощника."""
    if kind == "dm":
        return f"✉️ {b['to']}: «{b['text']}»"
    if kind == "reminder":
        return f"⏰ Напомню {b['when']}: {b['text']}"
    if kind == "event":
        return f"📅 {b['when']} — {b['title']} (календарь «{b['where']}»)"
    return ""


def undo_button(d) -> dict:
    """«Отменить» для сделанного: портал рисует строку (line) с тихой ссылкой «Отменить» в конце."""
    b = json.loads(d["body"])
    return {"text": "Отменить", "data": f"undo:{d['id']}", "line": done_line(d["kind"], b)}


def draft_buttons(draft_id: int, kind: str = "") -> list:
    ok = {"event": "✅ Добавить в календарь", "group": "✅ Создать", "topic": "✅ Создать"}.get(kind, "✅ Отправить")
    return [[{"text": ok, "data": f"draft:send:{draft_id}"}],
            [{"text": "✏️ Изменить", "data": f"draft:edit:{draft_id}"}, {"text": "❌ Отмена", "data": f"draft:cancel:{draft_id}"}]]


def draft_preview(kind: str, body: dict) -> str:
    if kind == "dm":
        return f"✉️ Сообщение для {body['to']} (уйдёт от вашего имени)\n\n{body['text']}"
    if kind == "event":
        who = ", ".join(body.get("tags") or []) or "все"
        notes = f"\n{body['notes']}" if body.get("notes") else ""
        return f"📅 Событие в календаре «{body['where']}»\n\n{body['title']}\n{body['when']} · для: {who}{notes}"
    if kind == "post":
        return f"📝 Черновик поста → {body['where']}\n\n{body['text']}"
    if kind == "poll":
        opts = "\n".join(f"• {o}" for o in body["options"])
        flags = "анонимный" if body.get("anonymous") else "неанонимный"
        return f"📊 Черновик опроса → {body['where']}\n\n{body['question']}\n{opts}\n({flags}{', несколько ответов' if body.get('multiple') else ''})"
    if kind == "group":
        return f"👥 Новая группа {body.get('icon') or ''} «{body['title']}», уровень доступа {body['level']}".replace("  ", " ")
    rules = [r for r, on in (("оповещения", body.get("loud")),
                             ("пишут только: " + ", ".join(body.get("write_tags") or []), body.get("write_tags")),
                             ("приём документов для: " + ", ".join(body.get("inbox_tags") or []), body.get("inbox_tags"))) if on]
    return f"{body.get('icon') or '#️⃣'} Новый топик «{body['title']}» в «{body['where']}»" + (f"\n{'; '.join(rules)}" if rules else "")


class Kot:
    def __init__(self, portal: Portal, house: House, connectors: dict | None = None, max_parallel: int = 2):
        self.portal, self.house, self.connectors = portal, house, connectors or {}
        self.sem = asyncio.Semaphore(max_parallel)
        self.info: dict = {}

    async def start(self) -> None:
        self.info = await self.portal.info()
        log.info("assistant level %s (%s) started", self.info["level"], self.info["name"])

    async def run_forever(self) -> None:
        backoff = 1
        while not self.info:   # портал может подниматься дольше помощника
            try:
                await self.start()
            except Exception as e:  # noqa: BLE001
                log.warning("portal not ready: %s", e)
                await asyncio.sleep(backoff)
                backoff = min(30, backoff * 2)
        backoff = 1
        asyncio.create_task(self.digest_loop())
        while True:
            try:
                batch = await self.portal.tasks(timeout=25)
                backoff = 1
            except Exception as e:  # noqa: BLE001 — портал недоступен: ждём и пробуем снова
                log.warning("portal unavailable: %s", e)
                await asyncio.sleep(backoff)
                backoff = min(60, backoff * 2)
                continue
            for t in batch:
                asyncio.create_task(self.process(t))

    # --- ночная сводка: общее представление о чатах ---------------------------------------------

    async def digest_loop(self) -> None:
        """Пересказ топиков понемногу: каждый час — по топикам, где набралось DIGEST_EVERY новых сообщений;
        раз в сутки (после DIGEST_HOUR) — по всем, где есть хоть что-то новое."""
        while True:
            now = datetime.now().astimezone()
            full = now.hour >= DIGEST_HOUR and self.house.get("digest_day") != now.date().isoformat()
            try:
                await self.digest(min_new=1 if full else DIGEST_EVERY)
                if full:
                    self.house.put("digest_day", now.date().isoformat())
            except Exception:  # noqa: BLE001 — сводка необязательна, попробуем через час
                log.exception("digest failed")
            await asyncio.sleep(3600)

    async def digest(self, min_new: int = 1) -> int:
        """Пройти по новым сообщениям каждого топика и записать короткую выжимку в домик; заодно — запомнить
        устойчивое о людях. Возвращает, по скольким топикам записана сводка."""
        day = datetime.now().astimezone().date().isoformat()
        done = 0
        for g in await self.portal.topics():
            for t in g["topics"]:
                if t.get("inbox_tags") or t.get("assistant"):   # приём документов — личное; свой топик — не нужно
                    continue
                last = self.house.digest_last(t["id"])
                msgs = [m for m in await self.portal.messages(g["id"], t["id"], limit=150) if m["id"] > last]
                msgs = [m for m in msgs if m.get("kind") != "service"]
                if len(msgs) < max(1, min_new):
                    continue
                place = f"{g['title']} › {t['title']}"
                chat = "\n".join(f"{str(m['created_at'])[:16].replace('T', ' ')} {m['sender']}: "
                                 f"{(m.get('text') or '(вложение)')[:500]}" for m in msgs)
                prompt = (f"Сводка по топику «{place}». Новые сообщения:\n{chat}\n\n"
                          "Сделай короткую выжимку для себя (до 600 символов, обычным текстом, пунктами через «•»): "
                          "что решили, кто за что взялся, что осталось открытым (поручения, вопросы без ответа), "
                          "важные факты — даты, количества, номера заказов. Без пересказа болтовни и приветствий. "
                          "Если узнал устойчивое о сотрудниках (как их называют, кто чем занимается) — сохрани через "
                          f"remember_person. Если ничего существенного — ответь {SKIP}.")
                ctx = Ctx(level=self.info.get("level", 1), request=uuid.uuid4().hex,
                          requester={"id": 0, "name": "ночная сводка", "level": self.info.get("level", 1), "role": "member"},
                          chat={"id": g["id"], "kind": "group", "title": g["title"], "level": g["level"]},
                          topic={"id": t["id"], "title": t["title"]}, portal=self.portal, house=self.house,
                          connectors=self.connectors)
                out = (await engines.ask(prompt, prompts.system(self.info, ctx), ctx) or "").strip()
                text = "" if not out or SKIP in out.upper() else out[:1200]
                self.house.save_digest(t["id"], day, place, text, max(m["id"] for m in msgs))
                done += bool(text)
        log.info("digest: %s topics", done)
        return done

    async def process(self, t: dict) -> None:
        async with self.sem:
            try:
                if not self.house.seen(t["id"]):
                    await self.handle(t)
            except Exception:
                log.exception("task %s failed", t.get("id"))
            finally:
                self.house.mark(t["id"])
                with suppress(Exception):
                    await self.portal.done(t["id"])

    async def handle(self, t: dict) -> None:
        if t["kind"] == "task":
            await self.on_task(t)
        elif t["kind"] == "button":
            await self.on_button(t)
        elif t["kind"] == "hint":
            await self.on_hint(t)
        elif t["kind"] == "watch":
            await self.on_watch(t)
        elif t["kind"] == "file":
            await self.on_file(t)

    # --- общее -----------------------------------------------------------------------------

    def ctx(self, t: dict, request: str | None = None) -> Ctx:
        return Ctx(level=self.info.get("level", 1), request=request or uuid.uuid4().hex, requester=t["requester"],
                   chat=t["chat"], topic=t.get("topic"), portal=self.portal, house=self.house,
                   connectors=self.connectors, message_id=(t.get("message") or {}).get("id"))

    @staticmethod
    def place(t: dict) -> tuple[int, int | None]:
        return t["chat"]["id"], (t["topic"] or {}).get("id")

    async def _typing(self, t: dict) -> None:
        chat_id, topic_id = self.place(t)
        while True:
            with suppress(Exception):
                await self.portal.typing(chat_id, topic_id)
            await asyncio.sleep(4)

    async def think(self, t: dict, prompt: str, request: str, answer_id: int | None = None) -> str:
        ctx = self.ctx(t, request)
        typing = asyncio.create_task(self._typing(t))

        async def on_step(kind: str) -> None:
            # долгий шаг — показать в «думает…», чтобы не казалось, что помощник завис
            if kind == "web" and answer_id:
                with suppress(PortalError):
                    await self.portal.edit(answer_id, text=f"🔎 {self.info.get('name', 'Помощник')} ищет в интернете… "
                                                          "Это займёт 1–3 минуты.")
        try:
            return await engines.ask(prompt, prompts.system(self.info, ctx), ctx, on_step)
        finally:
            typing.cancel()

    # --- задачи ------------------------------------------------------------------------------

    async def on_task(self, t: dict) -> None:
        msg, who = t["message"], t["requester"]
        chat_id, topic_id = self.place(t)
        text = (msg.get("text") or "").strip()

        pending = self.house.pop_pending(chat_id, topic_id, who["id"])
        if pending:
            await self.portal.delete(pending["ask_id"])
            await self.portal.delete(msg["id"])
            if pending["kind"] == "more":
                row = self.house.answer(pending["ref"])
                if row is not None and text:
                    await self.portal.edit(row["answer_id"], text="⏳ Дополняю ответ…", clear_buttons=True)
                    prompt = f"{row['prompt']}\n\nДополнение от сотрудника:\n{text}"
                    await self.answer(t, row["answer_id"], prompt, row["task_id"])
            elif pending["kind"] == "edit" and text:
                await self.edit_draft(t, pending["ref"], text)
            return

        files = await self.take_attachments(t)
        if not text and not files:
            await self.portal.post(chat_id, "Опишите задачу текстом или пришлите документ.", topic_id, reply_to_id=msg["id"])
            return
        prompt = (f"{self.context_block(t)}Запрос от: {prompts.describe(t)}\n\n"
                  f"Задача:\n{text or '(без текста, только вложения)'}{files}")
        # в личке с помощником цитата не нужна — и так ясно, на что ответ; в группе — нужна
        answer_id = await self.portal.post(chat_id, f"⏳ {self.info.get('name', 'Помощник')} думает…", topic_id,
                                           reply_to_id=None if t["chat"]["kind"] == "assistant" else msg["id"])
        await self.answer(t, answer_id, prompt, msg["id"])

    def context_block(self, t: dict) -> str:
        """Контекст разговора в три слоя (как у агентов с памятью): пересказ топика за неделю (сводки),
        дословный хвост последних сообщений с подсказками помощника; архив старше недели — инструментом."""
        parts = []
        topic = t.get("topic") or {}
        if topic.get("id"):
            rows = self.house.digests(topic["id"], DIGEST_DAYS)
            if rows:
                week = "\n".join(f"{r['day']}: {r['text']}" for r in rows)[:2500]
                parts.append(f"Пересказ этого топика за неделю (твои сводки, свежее сверху):\n{week}")
        me = self.info.get("name", "Помощник")
        lines = []
        for r in t.get("recent") or []:
            try:
                at = datetime.fromisoformat(str(r.get("at"))).astimezone().strftime("%d.%m %H:%M")
            except ValueError:
                at = ""
            lines.append(f"[#{r.get('id')} {at}] {me if r.get('kot') else r.get('who') or '—'}: {r.get('text') or ''}")
            if r.get("hint"):
                lines.append(f"[{at}] {me} (подсказка под этим сообщением): {r['hint']}")
            if r.get("offer"):
                lines.append(f"[{at}] {me} (предложил автору): {r['offer']}")
        if lines:
            parts.append("Недавний разговор здесь (старые сверху):\n" + "\n".join(lines))
        return "\n\n".join(parts) + "\n\n" if parts else ""

    async def on_hint(self, t: dict) -> None:
        """Сообщение в общем топике: помощник по смыслу решает — к нему обращаются (по имени или продолжая
        недавний разговор с ним) и тогда отвечает полноценно; подсказать коллегам тихим окошком; предложить
        автору напоминание; или промолчать."""
        msg = t["message"]
        text = (msg.get("text") or "").strip()
        if not text:
            return
        name_note = " В сообщении есть твоё имя — проверь, к тебе ли это (а не о животном или о ком-то другом)." \
            if t.get("called") else ""
        prompt = (f"{self.context_block(t)}Новое сообщение в общем чате от: {prompts.describe(t)}\n\n{text}\n\n"
                  f"Реши по смыслу, что это, и сделай одно из четырёх.{name_note}\n"
                  "1) Тебя просят сделать работу: документ или файл, список, таблицу, событие, напоминание, сообщение "
                  "коллеге, поиск в интернете, подробный разбор — позвали по имени ИЛИ это продолжение либо уточнение "
                  "недавней просьбы этого человека к тебе (смотри «Недавний разговор» — имя повторять не обязательно). "
                  f"Тогда ответь одним словом {TAKE} — работу сделаешь следующим шагом, полным сообщением в топике.\n"
                  "2) Вопрос-факт, на который хватит 1–2 предложений (сколько, когда, где, кто), — даже если тебя "
                  "позвали по имени или вопрос продолжает разговор с тобой: точный ответ есть в переписке, документах "
                  f"или календаре — найди его инструментами и ответь подсказкой: 1–2 коротких предложения (до {HINT_SOFT} символов, "
                  "одним абзацем), с источником ссылкой: [кто, где, когда](#m123) на сообщение или [«файл»](#a45) на файл, без "
                  "приветствий.\n"
                  "3) Поручение или просьба к конкретным коллегам на потом (когда кто-то появится, придёт, освободится, "
                  "к сроку) — найди этих людей (list_employees; «Ира» — Ирина, фамилия — тоже имя) и предложи автору "
                  "напоминание через offer_reminder: кому, что сделать (коротко, по сути), «или» — any_of, «когда "
                  f"появится» — at=online. Предложение видит только автор. После этого ответь {SKIP}.\n"
                  f"4) Иначе (болтовня, вопрос конкретному человеку, точного ответа нет, людей не понять) — {SKIP}.")
        ctx = self.ctx(t)
        try:
            out = (await engines.ask(prompt, prompts.system(self.info, ctx), ctx) or "").strip()
        except Exception as e:  # noqa: BLE001 — подсказка необязательна
            log.warning("hint failed: %s", e)
            return
        log.info("hint for message %s: %s", msg["id"], out[:120].replace(chr(10), " ") or "(empty)")
        if out.upper().startswith(TAKE):
            await self.take_over(t)
            return
        if not out or SKIP in out.upper():
            return
        with suppress(PortalError):
            await self.portal.hint(msg["id"], short_hint(out, HINT_SOFT))

    async def take_over(self, t: dict) -> None:
        """К помощнику обратились в общем топике — полноценный ответ сообщением в топике (с инструментами,
        строками о сделанном и «Отменить»), как в его собственном топике."""
        msg = t["message"]
        chat_id, topic_id = self.place(t)
        text = (msg.get("text") or "").strip()
        prompt = (f"{self.context_block(t)}Запрос от: {prompts.describe(t)}\n\nЗадача (к тебе обратились в общем топике; "
                  "если это продолжение недавнего разговора — доделай начатое с учётом уточнения):\n"
                  f"{text}\n\nОтвечаешь сообщением в общем топике — его видят все участники.")
        answer_id = await self.portal.post(chat_id, f"⏳ {self.info.get('name', 'Помощник')} думает…", topic_id,
                                           reply_to_id=msg["id"])
        await self.answer(t, answer_id, prompt, msg["id"])

    async def on_watch(self, t: dict) -> None:
        """Новое сообщение в разговоре, где есть открытые напоминания: по смыслу решить — снять, поменять
        или ничего не делать. Молча: в чат не пишет, автору напоминания строчку присылает портал."""
        msg = t["message"]
        text = (msg.get("text") or "").strip()
        rows = t.get("reminders") or []
        if not text or not rows:
            return
        lst = "\n".join(f"№{r['id']}: для {r.get('user')}"
                        f"{' (или другому — кто первый появится)' if r.get('group') else ''}, "
                        f"{'когда появится' if r.get('on_online') else r.get('due_at')}; поставил "
                        f"{r.get('author') or r.get('user')}: «{r['text']}»" for r in rows)
        prompt = (f"{self.context_block(t)}Новое сообщение от: {prompts.describe(t)}\n\n{text}\n\n"
                  f"В этом разговоре ждут открытые напоминания:\n{lst}\n\n"
                  "Реши по смыслу: это сообщение отменяет какое-то напоминание (уже сделали, не нужно, передумали, "
                  "сделает другой) — сними его через cancel_linked_reminder с короткой причиной словами сообщения; "
                  "меняет (другое время, другой текст, «лучше завтра») — change_linked_reminder; не касается их или "
                  "непонятно — ничего не делай. Если сомневаешься — не трогай. При необходимости прочитай "
                  f"предыдущие сообщения топика (read_messages). В конце ответь {SKIP}.")
        ctx = self.ctx(t)
        try:
            await engines.ask(prompt, prompts.system(self.info, ctx), ctx)
        except Exception as e:  # noqa: BLE001 — слежение необязательно
            log.warning("watch failed: %s", e)

    async def answer(self, t: dict, answer_id: int, prompt: str, task_id: int) -> None:
        chat_id, topic_id = self.place(t)
        request = uuid.uuid4().hex
        try:
            text = await self.think(t, prompt, request, answer_id)
        except Exception as e:  # noqa: BLE001
            log.error("ai failed: %s", e)
            with suppress(PortalError):
                await self.portal.edit(answer_id, text="⚠️ Не получилось получить ответ. Попробуйте чуть позже.")
            return
        # служебное «ПРОПУСК» людям не показываем: нечего сказать и ничего не сделано — «думает…» просто убрать
        text = re.sub(rf"\b{SKIP}\b\.?", "", text or "", flags=re.IGNORECASE).strip()
        text = re.sub(r"^\s*Sources:\s*$", "Источники:", text, flags=re.MULTILINE)
        if not text and not self.house.done_for(request) and not self.house.drafts_for(request):
            with suppress(PortalError):
                await self.portal.delete(answer_id)
            return
        # сделанное сразу (сообщение коллеге, напоминание, событие) — строками под ответом, у каждой «Отменить»;
        # строку и тихую ссылку рисует портал из кнопки (undo_button.line)
        done = self.house.done_for(request)
        text = (text or "").strip() or ("Готово." if done else "Не получилось сформулировать ответ. Переформулируйте задачу.")
        buttons = [[undo_button(d)] for d in done] + answer_buttons(answer_id)
        try:
            await self.portal.edit(answer_id, text=text[:MAX_LEN], buttons=buttons)
        except PortalError:
            return   # ответ успели удалить
        for d in done:
            self.house.set_draft(d["id"], preview_id=answer_id)
        self.house.save_answer(answer_id, task_id, t["requester"]["id"], chat_id, topic_id, prompt)
        for d in self.house.drafts_for(request):   # посты, опросы, группы, топики — по-прежнему черновиком
            await self.show_draft(chat_id, topic_id, d)

    async def take_attachments(self, t: dict) -> str:
        """Вложения задачи — в домик; их текст — в запрос."""
        out = []
        for a in t["message"].get("attachments") or []:
            try:
                data = await self.portal.file(a["id"])
            except PortalError:
                continue
            fid = self.house.store_file(a["id"], a["filename"], data, "чат с помощником",
                                        t["requester"]["name"], str(t["message"]["created_at"]))
            text = (self.house.read_file(fid) or {}).get("text") or ""
            out.append(f"\n\nВложение «{a['filename']}» (файл {fid} в домике):\n" +
                       (text[:ATTACH_TEXT] if text else f"({'фото' if a['kind'] == 'photo' else 'файл'} без извлекаемого текста)"))
        return "".join(out)

    # --- кнопки --------------------------------------------------------------------------------

    async def on_button(self, t: dict) -> None:
        data, who, msg = t.get("data", ""), t["requester"], t["message"]
        chat_id, topic_id = self.place(t)
        kind, _, rest = data.partition(":")
        if kind == "undo":
            await self.undo(t, int(rest or 0))
            return
        if kind == "restore":   # «Вернуть» под строчкой «Снял напоминание…»
            try:
                await self.portal.restore_reminder(int(rest or 0), who["id"])
            except PortalError as e:
                await self.portal.edit(msg["id"], clear_buttons=True)
                if e.status in (403, 404):
                    return
                await self.portal.post(chat_id, f"⚠️ Не получилось вернуть: {e.detail}", topic_id)
                return
            text = (msg.get("text") or "").replace("↩️ Снял напоминание", "✅ Вернул напоминание", 1)
            await self.portal.edit(msg["id"], text=text, clear_buttons=True)
            return
        if kind == "draft":
            action, _, sid = rest.partition(":")
            await self.on_draft_button(t, action, int(sid or 0))
            return
        row = self.house.answer(int(rest or 0))
        if row is None:
            await self.portal.edit(msg["id"], clear_buttons=True)
            return
        if row["user_id"] != who["id"]:
            return   # кнопки — для автора запроса
        if kind == "ok":
            self.house.drop_answer(row["answer_id"])
            await self.portal.edit(row["answer_id"], clear_buttons=True)
        elif kind == "bad":
            self.house.drop_answer(row["answer_id"])
            await self.portal.delete(row["answer_id"])
            await self.portal.delete(row["task_id"])
        elif kind == "more":
            ask = await self.portal.post(chat_id, "✏️ Напишите, что добавить к запросу.", topic_id,
                                         reply_to_id=row["answer_id"])
            self.house.set_pending(chat_id, topic_id, who["id"], "more", row["answer_id"], ask)

    async def undo(self, t: dict, did: int) -> None:
        """«Отменить» под ответом: убрать сделанное (сообщение коллеге, напоминание, событие)."""
        who, msg = t["requester"], t["message"]
        d = self.house.draft(did)
        if d is None or d["requester_id"] != who["id"]:
            return
        b = json.loads(d["body"])
        if d["status"] == "done":
            try:
                if d["kind"] == "dm":
                    await self.portal.undo_dm(b["message_id"], who["id"])
                elif d["kind"] == "reminder":
                    await self.portal.cancel_reminder(b["reminder_id"], who["id"])
                elif d["kind"] == "event":
                    await self.portal.undo_event(b["event_id"], who["id"])
            except PortalError as e:
                if e.status != 404:   # уже нет (напоминание пришло, событие удалили) — просто снимаем кнопку
                    raise
            self.house.set_draft(did, status="undone")
        line = done_line(d["kind"], b)
        text = msg.get("text") or ""
        gone = f"↩️ Отменено — {line.split(' ', 1)[-1]}"
        # в старых ответах строка была в тексте — заменяем; в новых её рисует портал из кнопки — дописываем итог
        text = text.replace(line, gone, 1) if line in text else f"{text}\n\n{gone}"
        rows = [[x for x in row if x.get("data") != f"undo:{did}"] for row in (msg.get("buttons") or [])]
        await self.portal.edit(msg["id"], text=text, buttons=[r for r in rows if r] or None, clear_buttons=not any(rows))

    async def show_draft(self, chat_id: int, topic_id: int | None, d, reply_to: int | None = None,
                         preview_id: int | None = None) -> None:
        text = draft_preview(d["kind"], json.loads(d["body"]))
        if preview_id:
            await self.portal.edit(preview_id, text=text, buttons=draft_buttons(d["id"], d["kind"]))
        else:
            preview_id = await self.portal.post(chat_id, text, topic_id, reply_to_id=reply_to,
                                                buttons=draft_buttons(d["id"], d["kind"]))
        self.house.set_draft(d["id"], preview_id=preview_id, chat_id=chat_id, topic_id=topic_id or 0)

    async def on_draft_button(self, t: dict, action: str, draft_id: int) -> None:
        who, msg = t["requester"], t["message"]
        d = self.house.draft(draft_id)
        if d is None or d["status"] != "new":
            await self.portal.edit(msg["id"], clear_buttons=True)
            return
        if d["requester_id"] != who["id"]:
            return
        body = json.loads(d["body"])
        chat_id, topic_id = self.place(t)
        if action == "cancel":
            self.house.set_draft(draft_id, status="cancelled")
            await self.portal.edit(msg["id"], text="❌ Черновик отменён.", clear_buttons=True)
        elif action == "edit":
            ask = await self.portal.post(chat_id, "✏️ Напишите, что изменить в черновике.", topic_id, reply_to_id=msg["id"])
            self.house.set_pending(chat_id, topic_id, who["id"], "edit", draft_id, ask)
        elif action == "send":
            self.house.set_draft(draft_id, status="sending")   # двойное нажатие не отправит дважды
            try:
                await self.execute(d["kind"], body, who["id"])
            except PortalError as e:
                self.house.set_draft(draft_id, status="new")
                await self.portal.post(chat_id, f"⚠️ Не получилось: {e.detail}", topic_id, reply_to_id=msg["id"])
                return
            self.house.set_draft(draft_id, status="sent")
            await self.portal.edit(msg["id"], text="✅ Готово\n\n" + draft_preview(d["kind"], body), clear_buttons=True)

    async def execute(self, kind: str, body: dict, requester_id: int) -> None:
        if kind == "post":
            await self.portal.post(body["chat_id"], body["text"], body["topic_id"])
        elif kind == "poll":
            await self.portal.poll(body["chat_id"], body["topic_id"], body["question"], body["options"],
                                   body.get("anonymous", False), body.get("multiple", False))
        elif kind == "group":
            await self.portal.create_group(requester_id, body["title"], body["level"], body.get("icon"))
        elif kind == "dm":
            await self.portal.send_dm(requester_id, body["to_id"], body["text"])
        elif kind == "event":
            await self.portal.create_event(requester_id, body["chat_id"], body["title"], body["starts_at"],
                                           ends_at=body.get("ends_at"), all_day=bool(body.get("all_day")),
                                           notes=body.get("notes"), tags=body.get("tags") or [])
        elif kind == "topic":
            await self.portal.create_topic(requester_id, body["chat_id"], body["title"],
                                           write_tags=body.get("write_tags") or [], inbox_tags=body.get("inbox_tags") or [],
                                           loud=bool(body.get("loud")),
                                           icon=body.get("icon"))

    async def edit_draft(self, t: dict, draft_id: int, change: str) -> None:
        d = self.house.draft(draft_id)
        if d is None or d["status"] != "new":
            return
        chat_id, topic_id = self.place(t)
        await self.portal.edit(d["preview_id"], text="⏳ Переделываю черновик…", clear_buttons=True)
        request = uuid.uuid4().hex
        prompt = (f"Запрос от: {prompts.describe(t)}\n\nВот черновик:\n{draft_preview(d['kind'], json.loads(d['body']))}\n\n"
                  f"Просят изменить:\n{change}\n\nПодготовь новый вариант тем же инструментом (draft_*), "
                  "в то же место, если не сказано иное. Старый черновик будет заменён.")
        try:
            text = await self.think(t, prompt, request)
        except Exception as e:  # noqa: BLE001
            log.error("ai failed (draft edit): %s", e)
            text = ""
        new = self.house.drafts_for(request)
        if not new:
            await self.show_draft(chat_id, topic_id, d, preview_id=d["preview_id"])
            await self.portal.post(chat_id, text or "⚠️ Не получилось изменить черновик. Попробуйте ещё раз.",
                                   topic_id, reply_to_id=d["preview_id"])
            return
        self.house.set_draft(draft_id, status="replaced")
        await self.show_draft(chat_id, topic_id, new[0], preview_id=d["preview_id"])
        for extra in new[1:]:
            await self.show_draft(chat_id, topic_id, extra, reply_to=d["preview_id"])

    # --- файлы в домик ----------------------------------------------------------------------------

    async def on_file(self, t: dict) -> None:
        a = t["attachment"]
        data = await self.portal.file(a["id"])
        where = t["chat"]["title"] + (f" › {t['topic']['title']}" if t.get("topic") else "")
        self.house.store_file(a["id"], a["filename"], data, where, t["message"]["sender"], str(t["message"]["created_at"]))
        log.info("file stored: %s (%s)", a["filename"], where)
