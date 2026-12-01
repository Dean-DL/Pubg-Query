import os
import yaml
from typing import List, Tuple, Dict
from app.utils.logger import logger
from app.guilds import GUILDS, load_group_registry
from app.paths import DATA_ROOT, DESKTOP

BASE_DIR = str(DATA_ROOT)
CONFIG_DIR = os.path.join(BASE_DIR, "config")

GLOBAL_CONFIG: Dict = {}
ACCOUNT_GROUPS: List[Tuple[str, List[str]]] = []      # 7XI
ACCOUNT_701_GROUPS: List[Tuple[str, List[str]]] = []    # 701
BN_ACCOUNT_GROUPS: List[Tuple[str, List[str]]] = []    # 波妞
API_KEYS: List[str] = []
ACCOUNT_LISTS = {"hwx": ACCOUNT_GROUPS, "bn": BN_ACCOUNT_GROUPS, "701": ACCOUNT_701_GROUPS}

# 常量映射
BAN_STATUS_MAP = {
    "Innocent": "✅ 正常",
    "TemporaryBan": "⚠️ 临时封禁",
    "PermanentBan": "❌ 永久封禁"
}
RANK_TIER_MAP = {
    "Bronze": "青铜",
    "Silver": "白银",
    "Gold": "黄金",
    "Platinum": "铂金",
    "Crystal": "水晶",
    "Diamond": "钻石",
    "Master": "大师",
    "Survivor": "生存者"
}
MATCH_MODE_CN_MAP = {
    "solo": "单人TPP",
    "solo-fpp": "单人FPP",
    "duo": "双人TPP",
    "duo-fpp": "双人FPP",
    "squad": "四人TPP",
    "squad-fpp": "四人FPP"
}

def load_config() -> None:

    # 加载config.yaml
    config_path = os.path.join(CONFIG_DIR, "config.yaml")
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"配置文件不存在: {config_path}")
    with open(config_path, 'r', encoding='utf-8') as f:
        loaded_config = yaml.safe_load(f)
    if not isinstance(loaded_config, dict):
        raise ValueError("config.yaml 必须是配置对象")
    GLOBAL_CONFIG.clear()
    GLOBAL_CONFIG.update(loaded_config)
    logger.info("✅ 系统配置文件加载成功")

    load_group_registry(CONFIG_DIR)
    # Keep the original list references while loading registered groups.
    for guild in GUILDS:
        path = os.path.join(CONFIG_DIR, guild["file"])
        if not os.path.exists(path):
            if guild["storage"] == "hwx":
                raise FileNotFoundError(f"账号文件不存在: {path}")
            names = []
            logger.warning("%s 账号文件不存在", guild["name"])
        else:
            with open(path, encoding="utf-8-sig") as stream:
                names = list(dict.fromkeys(line.strip() for line in stream
                    if line.strip() and not line.lstrip().startswith("#")))
        ACCOUNT_LISTS.setdefault(guild["storage"], [])[:] = [(guild["name"] + "全量账号", names)]
        logger.info("✅ 加载%s账号: %d 个", guild["name"], len(names))
    for inactive in set(ACCOUNT_LISTS) - {guild["storage"] for guild in GUILDS}:
        del ACCOUNT_LISTS[inactive]

    # 加载API Keys
    api_keys_path = os.path.join(CONFIG_DIR, "api_keys.txt")
    if not os.path.exists(api_keys_path):
        raise FileNotFoundError(f"API Key文件不存在: {api_keys_path}")
    with open(api_keys_path, 'r', encoding='utf-8-sig') as f:
        API_KEYS[:] = list(dict.fromkeys(line.strip() for line in f if line.strip() and not line.lstrip().startswith('#')))
    if not API_KEYS and not DESKTOP:
        raise ValueError("api_keys.txt 中没有有效的API Key")
    logger.info(f"✅ 加载API Key: {len(API_KEYS)} 个")

# 初始化加载配置
try:
    load_config()
except Exception:
    logger.error("配置加载失败，请检查配置文件格式和必填项")
