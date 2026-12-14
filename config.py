import os
from dotenv import load_dotenv; load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "0")
SUPPORT_GROUP_ID = int(os.getenv("SUPPORT_GROUP_ID", "0"))
SUPPORT_TIMEZONE = os.getenv("SUPPORT_TIMEZONE", "Europe/Bratislava")

# MariaDB
DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = os.getenv("DB_USER", "pcklub_bot")
DB_PASSWORD = os.getenv("DB_PASSWORD", "strong_password_here")
DB_NAME = os.getenv("DB_NAME", "support_pcklub_bot")

# State machine
TICKET_REOPEN_DAYS = int(os.getenv("TICKET_REOPEN_DAYS", "1"))        # 24 години на повторне відкриття resolved -> open та автоархівацію
TICKET_AUTO_CLOSE_DAYS = int(os.getenv("TICKET_AUTO_CLOSE_DAYS", "3"))  # Автозакриття waiting_for_user -> resolved
HISTORY_PREVIEW_TTL_MINUTES = int(os.getenv("HISTORY_PREVIEW_TTL_MINUTES", "30"))  # Час життя тимчасової гілки перегляду історії

ALERT_GROUP_ID = int(os.getenv("ALERT_GROUP_ID", "0"))
ALERT_TOPIC_ID = int(os.getenv("ALERT_TOPIC_ID", "0"))

SUPPORT_WORK_START_TIME = int(os.getenv("SUPPORT_WORK_START_TIME", "10"))
SUPPORT_WORK_END_TIME = int(os.getenv("SUPPORT_WORK_END_TIME", "22"))

DEBUG = os.getenv("DEBUG", "0").strip().lower() in ("1", "true", "yes", "on")
