import base64
import hashlib
import hmac
import os
import re
import secrets
import unicodedata


def username_pair(value):
    value = unicodedata.normalize("NFKC", value).strip()
    if not 3 <= len(value) <= 40 or not re.fullmatch(r"[\w.\-]+", value, re.UNICODE):
        raise ValueError("用户名需为3至40个中文、字母、数字、下划线、点或短横线")
    return value, value.casefold()


def password_hash(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt + digest).decode()


def password_matches(password, encoded):
    try:
        raw = base64.b64decode(encoded.removeprefix("scrypt$"), validate=True)
        if len(raw) != 48 or not encoded.startswith("scrypt$"):
            return False
        calculated = hashlib.scrypt(password.encode(), salt=raw[:16], n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(calculated, raw[16:])
    except (ValueError, TypeError):
        return False


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def load_key(path, database_has_records=False):
    """Never replace a lost key for an existing encrypted database."""
    if os.path.exists(path):
        with open(path, "rb") as stream:
            return stream.read().strip()
    if database_has_records:
        raise ValueError("台账加密密钥缺失，请从备份恢复；不会生成新密钥覆盖已有数据")
    from cryptography.fernet import Fernet
    key = Fernet.generate_key()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(key + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        with open(path, "rb") as stream:
            key = stream.read().strip()
    return key
