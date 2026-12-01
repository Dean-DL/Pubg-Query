"""First-install configuration; never replaces existing private files."""
import copy
import os
from pathlib import Path

import yaml

DEFAULT_SETTINGS = {
    'admin_password': '',
    'scheduler': {'enable_auto_task': True, 'interval_hours': 2, 'task_gap_seconds': 0},
    'ledger': {'enable_auto_sync': True, 'sync_interval_hours': 2},
    'detection': {'requests_per_minute': 10, 'min_request_interval': 6.1,
                  'rate_limit_safety_margin': 0.1, 'api_timeout': 15,
                  'ban_check_times': 3, 'batch_size': 10},
}


def create_missing(path, content):
    """Exclusive creation: existing configuration, keys and rosters always win."""
    path = Path(path)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    return True


def existing_keys(root):
    path = Path(root) / 'config/api_keys.txt'
    if not path.exists():
        return []
    if path.stat().st_size > 1024 * 1024:
        raise ValueError('API Key文件过大，请检查原文件')
    return [line.strip() for line in path.read_text(encoding='utf-8-sig').splitlines()
            if line.strip() and not line.lstrip().startswith('#')]


def initialize_config(root, admin_password=None, api_keys=None, *, allow_empty_keys=False):
    root = Path(root).resolve()
    folder = root / 'config'
    config_path = folder / 'config.yaml'
    key_path = folder / 'api_keys.txt'
    # Validate all provided data before creating any files.
    if config_path.exists():
        settings = yaml.safe_load(config_path.read_text(encoding='utf-8-sig'))
        if not isinstance(settings, dict):
            raise ValueError('已有config.yaml格式无效，请恢复或修复原文件；未覆盖')
    else:
        if not isinstance(admin_password, str) or not 6 <= len(admin_password) <= 128:
            raise ValueError('首次创建配置需要6至128字符的管理密码')
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings['admin_password'] = admin_password
    if key_path.exists():
        if not existing_keys(root) and not allow_empty_keys:
            raise ValueError('已有api_keys.txt为空，请在原文件填写有效Key；未覆盖')
    elif (not api_keys and not allow_empty_keys) or any(not isinstance(key, str) or not key.strip()
             or '\n' in key or '\r' in key or key.strip().startswith('#') for key in (api_keys or ())):
        raise ValueError('首次创建API Key文件需要有效Key，不能留空')
    folder.mkdir(parents=True, exist_ok=True)
    (root / 'data').mkdir(exist_ok=True)
    (root / 'logs').mkdir(exist_ok=True)
    created = []
    if create_missing(config_path, yaml.safe_dump(settings, allow_unicode=True, sort_keys=False)):
        created.append('config/config.yaml')
    if not key_path.exists() and create_missing(key_path, '\n'.join(dict.fromkeys(key.strip() for key in (api_keys or ()))) + '\n'):
        created.append('config/api_keys.txt')
    for name, content in [('accounts.txt', ''), ('BN_Accounts.txt', ''), ('701_Accounts.txt', ''), ('groups.json', '[]\n')]:
        if create_missing(folder / name, content):
            created.append('config/' + name)
    return created
