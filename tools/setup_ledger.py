"""Initialize the private ledger interactively, without starting PUBG tasks."""
import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ledger.store import LedgerStore
from app.ledger.security import username_pair


def main():
    path = Path(os.environ.get("LEDGER_DB_PATH", str(ROOT / "data/ledger.sqlite3")))
    key = Path(os.environ.get("LEDGER_KEY_PATH", str(ROOT / "config/ledger.key")))
    store = LedgerStore(path, key)
    if path.exists() and store.initialize():
        print("台账已初始化。已有密码不会被重置，请在网页内修改密码。")
        return
    username = input("超级管理员用户名：").strip()
    username_pair(username)
    password = getpass.getpass("初始密码（不显示输入）：")
    repeat = getpass.getpass("再次输入初始密码：")
    if password != repeat or not 6 <= len(password) <= 128:
        raise ValueError("两次密码必须一致，长度6至128个字符")
    # Only salted password hashes enter SQLite. No plaintext bootstrap file is needed.
    store.initialize(username, password)
    if os.name != "nt":
        os.chmod(path, 0o600)
    print("台账初始化完成。请使用刚设置的账号登录；请备份数据库及原始密钥。")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        print("初始化失败，请检查用户名、输入一致性、文件权限及数据库/密钥配对。", file=sys.stderr)
        sys.exit(1)
