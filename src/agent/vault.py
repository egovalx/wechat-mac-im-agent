"""收件信息（手机号 / 地址）落库加密：标准库实现，不新增依赖。

- 算法：HMAC-SHA256 计数器模式密钥流异或 + HMAC-SHA256 完整性校验（encrypt-then-MAC）。
- 密钥：优先环境变量 AGENT_PRIVACY_KEY（任意字符串，内部 SHA-256 成 32 字节）；
  否则用数据库同目录的 .privacy.key（首次自动生成 32 字节随机密钥，权限 600）。
- 密文格式：enc:v1:<urlsafe-base64(nonce(16) | 密文 | tag(32))>；没有该前缀的值视为明文，原样返回。
- 换/删 .privacy.key 后旧密文解不开（解不开返回空串，不抛异常、不显示乱码）。
"""

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

PREFIX = "enc:v1:"
NONCE_SIZE = 16
TAG_SIZE = 32
KEY_ENV = "AGENT_PRIVACY_KEY"


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:length])


class Vault:
    def __init__(self, key: bytes):
        self.enc_key = hashlib.sha256(b"enc" + key).digest()
        self.mac_key = hashlib.sha256(b"mac" + key).digest()

    @classmethod
    def for_db(cls, path) -> "Vault":
        env = os.environ.get(KEY_ENV, "").strip()
        if env:
            return cls(hashlib.sha256(env.encode("utf-8")).digest())
        if str(path) == ":memory:":
            return cls(secrets.token_bytes(32))
        key_path = Path(path).parent / ".privacy.key"
        try:
            key = base64.urlsafe_b64decode(key_path.read_bytes().strip())
            if len(key) == 32:
                return cls(key)
        except (OSError, ValueError):
            pass
        key = secrets.token_bytes(32)
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_bytes(base64.urlsafe_b64encode(key))
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
        return cls(key)

    def encrypt(self, text: str) -> str:
        if not isinstance(text, str) or not text or text.startswith(PREFIX):
            return text
        data = text.encode("utf-8")
        nonce = secrets.token_bytes(NONCE_SIZE)
        stream = _keystream(self.enc_key, nonce, len(data))
        ct = bytes(a ^ b for a, b in zip(data, stream))
        tag = hmac.new(self.mac_key, nonce + ct, hashlib.sha256).digest()
        return PREFIX + base64.urlsafe_b64encode(nonce + ct + tag).decode("ascii")

    def decrypt(self, text: str) -> str:
        if not isinstance(text, str) or not text.startswith(PREFIX):
            return text
        try:
            blob = base64.urlsafe_b64decode(text[len(PREFIX):])
            nonce, ct, tag = blob[:NONCE_SIZE], blob[NONCE_SIZE:-TAG_SIZE], blob[-TAG_SIZE:]
            expected = hmac.new(self.mac_key, nonce + ct, hashlib.sha256).digest()
            if not hmac.compare_digest(tag, expected):
                return ""
            stream = _keystream(self.enc_key, nonce, len(ct))
            return bytes(a ^ b for a, b in zip(ct, stream)).decode("utf-8")
        except Exception:
            return ""