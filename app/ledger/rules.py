"""Workbook status rules and explicit China-local time conversion."""
from datetime import datetime, timedelta, timezone
import math

CHINA = timezone(timedelta(hours=8))
STATUS_OPTIONS = ["正常", "数据号", "3天", "3天号", "3天-举报秒踢", "举报秒踢号", "24", "永久", "上架", "已卖"]
DAY_OPTIONS = [1, 3, 7, 15, 30, 90, 365, 36500]
STATUS_LABELS = {"normal": "正常", "temp": "封禁中", "permanent": "永久封禁", "pending": "待登记封禁",
                 "data": "数据号", "sold": "已卖出", "unclassified": "待完善"}


def parse_start(value):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if not 2000 <= stamp.year <= 2100:
            raise ValueError()
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=CHINA)
        return stamp.timestamp()
    except (ValueError, TypeError, OverflowError):
        raise ValueError("封禁开始时间需为2000至2100年的有效日期时间，未标时区时按北京时间")


def local_time(stamp):
    return datetime.fromtimestamp(stamp, CHINA).strftime("%Y-%m-%d %H:%M:%S") if stamp is not None else ""


def classify(source):
    source = str(source or "").strip()
    if "永久" in source:
        return "permanent"
    if any(word in source for word in ("3天", "举报", "秒踢")) or source in ("24", "临时封禁", "封禁中"):
        return "pending"
    if source in ("正常", "正常可用", "已解封") or "上架" in source:
        return "normal"
    if "已卖" in source:
        return "sold"
    if "数据号" in source:
        return "data"
    return "unclassified"


def schedule(source, start=None, days=None, now=None):
    """Only an explicit complete time pair starts a temporary countdown."""
    state = classify(source)
    if state == "permanent":
        return "permanent", None, None, None
    if (start is None) != (days is None):
        raise ValueError("封禁开始时间和封禁天数需要同时填写")
    if start is None:
        return state, None, None, None
    if not math.isfinite(days) or not 1 / 1440 <= days <= 36500:
        raise ValueError("封禁天数需在1分钟至36500天之间")
    if days >= 36500:
        return "permanent", start, days, None
    until = start + days * 86400
    if now is not None and until <= now:
        return "normal", None, None, None
    return "temp", start, days, until
