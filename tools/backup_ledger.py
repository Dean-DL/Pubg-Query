"""Take a consistent SQLite backup with the original encryption key."""
import argparse
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ledger.store import LedgerStore


def main():
    parser = argparse.ArgumentParser(description="在线备份台账数据库及原始加密密钥")
    parser.add_argument("--destination", required=True, help="网站根目录之外的备份目录")
    args = parser.parse_args()
    path = Path(os.environ.get("LEDGER_DB_PATH", str(ROOT / "data/ledger.sqlite3")))
    key = Path(os.environ.get("LEDGER_KEY_PATH", str(ROOT / "config/ledger.key")))
    if not path.is_file() or not key.is_file():
        raise ValueError("数据库或原密钥不存在")
    store = LedgerStore(path, key)
    if not store.initialize():
        raise ValueError("台账未初始化")
    destination = Path(args.destination).resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = destination / ("ledger-" + stamp)
    folder.mkdir(parents=True, mode=0o700, exist_ok=False)
    try:
        store.backup(folder / "ledger.sqlite3")
        shutil.copyfile(key, folder / "ledger.key")
        if os.name != "nt":
            for item in folder.iterdir():
                os.chmod(item, 0o600)
        (folder / "RESTORE.txt").write_text(
            "停止项目后成对恢复 ledger.sqlite3 和 ledger.key。数据库放回 data，密钥放回 config。\n"
            "自定义路径时使用原 LEDGER_DB_PATH / LEDGER_KEY_PATH。不得用新生成密钥替换原密钥。\n",
            encoding="utf-8")
    except BaseException:
        # Keep any partial backup for diagnosis; never remove source data.
        print("备份未完成，请勿使用本次目录恢复。", file=sys.stderr)
        raise
    print("台账备份已完成：" + str(folder))


if __name__ == "__main__":
    main()
