"""按天轮换并限制保留数量，避免运行日志无限增长。"""
import logging
import os
from logging.handlers import TimedRotatingFileHandler
from app.paths import DATA_ROOT

LOG_DIR = os.path.join(DATA_ROOT, "logs")
os.makedirs(LOG_DIR, exist_ok=True)
logger = logging.getLogger("pubg_query")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    file_handler = TimedRotatingFileHandler(os.path.join(LOG_DIR, "app_current.log"), when="midnight", backupCount=14, encoding="utf-8")
    console_handler = logging.StreamHandler()
    for handler in (file_handler, console_handler):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
