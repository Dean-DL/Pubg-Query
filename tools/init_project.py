"""Repair a missing first-install config, then bootstrap the private ledger."""
import argparse
import getpass
import os
import sys
import sqlite3
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.bootstrap import initialize_config, existing_keys
from app.ledger.store import LedgerStore
from app.ledger.security import username_pair


def ask_password(label):
    password = getpass.getpass(label + '（不回显）：')
    repeat = getpass.getpass('再次输入：')
    if password != repeat or not 6 <= len(password) <= 128:
        raise ValueError('两次密码必须一致，长度6至128个字符')
    return password


def main():
    parser = argparse.ArgumentParser(description='初始化首次部署配置，仅补齐缺失文件，不启动PUBG检测')
    parser.add_argument('--root', default=str(ROOT))
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if not root.is_dir():
        raise ValueError('项目目录不存在')
    print('已有config和data不会被覆盖；如果有旧备份，应先恢复原目录。')
    admin_password = ask_password('批量检测管理密码') if not (root/'config/config.yaml').exists() else None
    keys = None
    if not existing_keys(root):
        if (root/'config/api_keys.txt').exists():
            raise ValueError('api_keys.txt为空，请用宝塔文件编辑器填入有效Key后重试；原文件未覆盖')
        key = getpass.getpass('PUBG API Key（不回显，不能为空）：').strip()
        if not key:
            raise ValueError('API Key不能为空')
        keys = [key]
    created = initialize_config(root, admin_password, keys)
    print('配置已就绪，补齐文件数：' + str(len(created)))
    store = LedgerStore(os.environ.get('LEDGER_DB_PATH', str(root/'data/ledger.sqlite3')),
                        os.environ.get('LEDGER_KEY_PATH', str(root/'config/ledger.key')))
    if store.initialize():
        print('已有台账保留，未重置任何用户密码。')
    else:
        username = input('台账超级管理员用户名：').strip()
        username_pair(username)
        password = ask_password('台账超级管理员密码')
        store.initialize(username, password)
        if os.name != 'nt':
            os.chmod(store.path, 0o600)
        print('台账超级管理员已创建。')
    print('初始化完成，请确保面板运行用户可写config、data、logs，再重启项目。')


if __name__ == '__main__':
    try:
        main()
    except ValueError as error:
        print('初始化未完成：' + str(error) + '。已有文件未替换。', file=sys.stderr)
        sys.exit(1)
    except (OSError, yaml.YAMLError, sqlite3.Error):
        print('初始化未完成：请检查已有配置格式、目录权限或原数据库/密钥配对。已有文件未替换。', file=sys.stderr)
        sys.exit(1)