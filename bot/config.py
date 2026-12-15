import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = int(os.environ["TELEGRAM_CHAT_ID"])
# Вторая группа — группа второго уровня доступа (там же топик ИИ помощника для неё).
MGMT_CHAT_ID = int(os.environ.get("TELEGRAM_MGMT_CHAT_ID") or 0)

# Приложение с my.telegram.org — для входа в аккаунт сотрудника при выключении звука топиков.
API_ID = int(os.environ.get("TELEGRAM_API_ID") or 0)
API_HASH = os.environ.get("TELEGRAM_API_HASH", "")

DATA_DIR = ROOT / "data"
LOGS_DIR = ROOT / "logs"
DATA_DIR.mkdir(exist_ok=True)
LOGS_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "bot.db"

# --- настройки компании: config/company.yaml (пример — company.example.yaml) ---------

_cfg_path = Path(os.environ.get("COMPANY_CONFIG") or ROOT / "config" / "company.yaml")
if not _cfg_path.exists():
    _cfg_path = ROOT / "config" / "company.example.yaml"
COMPANY = yaml.safe_load(_cfg_path.read_text(encoding="utf-8"))

COMPANY_NAME: str = COMPANY["company_name"]
BOT_NAME: str = COMPANY["assistant"]["name"]
AI_NAME: str = COMPANY["assistant"]["ai_name"]
BOT_EMOJI: str = COMPANY["assistant"].get("emoji", "")
MAIN_GROUP_TITLE: str = COMPANY["groups"]["main_title"]
LEVEL2_GROUP_TITLE: str = COMPANY["groups"]["level2_title"]
ANNOUNCE_TOPIC: str = COMPANY["topics"]["announcements"]
DOCS_TOPIC: str = COMPANY["topics"]["documents"]

# Тег участника (до 16 символов, без эмодзи) -> название рабочего топика его отдела.
# Звук бот оставляет только у этого топика и топика оповещений. None — звук не трогаем.
TAG_TOPIC: dict[str, str | None] = COMPANY["tags"]
ANNOUNCER_TAG: str = COMPANY["announcer_tag"]  # только с ним можно писать в оповещения
DOCS_TAG: str = COMPANY["docs_tag"]            # получатель документов
# Особые теги выдаёт только владелец группы (/tag в личке с ботом), при /start их нет.
# Они же дают второй уровень доступа к ИИ помощнику.
ADMIN_TAGS = [ANNOUNCER_TAG, DOCS_TAG]
# Из чего сотрудник выбирает при регистрации.
DEPARTMENTS = [t for t in TAG_TOPIC if t not in ADMIN_TAGS]
assert all(len(t) <= 16 for t in TAG_TOPIC), "тег Telegram — не длиннее 16 символов"

# Группы, которые знает ИИ помощник: имя для ИИ -> id чата.
GROUPS = {"общая": CHAT_ID, **({"второй уровень": MGMT_CHAT_ID} if MGMT_CHAT_ID else {})}
GROUP_TITLES = {CHAT_ID: MAIN_GROUP_TITLE, MGMT_CHAT_ID: LEVEL2_GROUP_TITLE}

INVITE_TTL_HOURS = 24
