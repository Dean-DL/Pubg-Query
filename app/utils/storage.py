"""小型配置文件的可靠读写；损坏时拒绝覆盖，写入采用同目录原子替换。"""
import json
import os
import tempfile


def atomic_write(path, content):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                         prefix=".pubg-", suffix=".tmp", delete=False) as stream:
            temporary_path = stream.name
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def read_json_list(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise ValueError("数据文件必须是对象列表，已停止读写以保护原数据")
    return data


def write_json_list(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
