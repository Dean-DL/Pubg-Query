"""Account-group registry and stable storage identities.

The original storage key remains an alias so existing account files and SQLite
results survive the 7XI rename without a data migration.
"""
import re
import unicodedata
from pathlib import Path
from app.utils.storage import read_json_list

DEFAULT_GUILDS = (
    {"key": "7xi", "storage": "hwx", "name": "7XI 公会", "file": "accounts.txt"},
    {"key": "bn", "storage": "bn", "name": "波妞公会", "file": "BN_Accounts.txt"},
    {"key": "701", "storage": "701", "name": "701 公会", "file": "701_Accounts.txt"},
)
GUILDS = [dict(guild) for guild in DEFAULT_GUILDS]
ACTIVE_GROUPS = [guild["storage"] for guild in GUILDS]
GUILD_NAMES = {guild["storage"]: guild["name"] for guild in GUILDS}
GROUP_FILE_MAP = {guild["storage"]: guild["file"] for guild in GUILDS}


def normalize_group_name(value):
    name = unicodedata.normalize("NFKC", value).strip()
    if not name or len(name) > 24 or any(unicodedata.category(char).startswith("C") for char in name):
        raise ValueError("分组名称需为1至24个可见字符")
    return name


def name_identity(value):
    # Existing guild suffixes are labels, not distinct group names.
    return re.sub(r"\s+", "", normalize_group_name(value)).removesuffix("公会").casefold()


def custom_group(key, name):
    if not isinstance(key, str) or not re.fullmatch(r"g[0-9a-f]{16}", key):
        raise ValueError("分组配置中的标识无效")
    return {"key": key, "storage": key, "name": normalize_group_name(name),
            "file": f"{key}_Accounts.txt"}


def register_group(guild):
    """Publish after disk commit; keep imported registry containers stable."""
    GUILDS.append(guild)
    ACTIVE_GROUPS.append(guild["storage"])
    GUILD_NAMES[guild["storage"]] = guild["name"]
    GROUP_FILE_MAP[guild["storage"]] = guild["file"]


def load_group_registry(config_dir):
    """Validate the whole file before changing live identities; never accept paths."""
    custom, keys = [], set()
    names = {name_identity(guild["name"]) for guild in DEFAULT_GUILDS}
    for row in read_json_list(Path(config_dir) / "groups.json"):
        if set(row) != {"key", "name"} or not isinstance(row["name"], str):
            raise ValueError("分组配置格式无效，原文件未覆盖")
        guild = custom_group(row["key"], row["name"])
        identity = name_identity(guild["name"])
        if guild["key"] in keys or identity in names:
            raise ValueError("分组配置包含重复名称或标识，原文件未覆盖")
        keys.add(guild["key"])
        names.add(identity)
        custom.append(guild)
    GUILDS[:] = [dict(guild) for guild in DEFAULT_GUILDS] + custom
    ACTIVE_GROUPS[:] = [guild["storage"] for guild in GUILDS]
    GUILD_NAMES.clear()
    GUILD_NAMES.update((guild["storage"], guild["name"]) for guild in GUILDS)
    GROUP_FILE_MAP.clear()
    GROUP_FILE_MAP.update((guild["storage"], guild["file"]) for guild in GUILDS)


def storage_group(value):
    value = value.strip().lower()
    for guild in GUILDS:
        if value in (guild["key"], guild["storage"]):
            return guild["storage"]
    raise ValueError("无效的账号分组")


def public_group(value):
    group = storage_group(value)
    return next(guild["key"] for guild in GUILDS if guild["storage"] == group)


def task_label(key):
    kind, _, group = key.partition("_")
    return f"{GUILD_NAMES.get(group, group)} {'段位检测' if kind == 'rank' else '封禁检测'}"


def status_category(value):
    value = str(value or "").strip()
    if value in ("✅ 正常", "正常", "Innocent"):
        return "normal"
    if value in ("⚠️ 临时封禁", "⚠ 临时封禁", "临时封禁", "TemporaryBan"):
        return "temp"
    if value in ("❌ 永久封禁", "永久封禁", "PermanentBan"):
        return "perm"
    return "unknown"
