"""模型配置与密钥管理。

对应 V0.4 任务书第二节、第四节。

**密钥边界（硬约束）**

* API Key **只**从本地环境变量 / ``.env`` 读取，**绝不**写入 SQLite
  业务字段、源代码、前端 JS、日志、URL 查询参数或 Prompt；
* UI 上**永不**回显明文——只有掩码形式（``sk-…abcd``）；
* 真实密钥由用户本人在本地网页填写，**不要求在聊天窗口发送**；
* 提供"清除密钥"功能。

**存储后端**

优先使用操作系统凭据存储（Windows Credential Manager / macOS Keychain /
Secret Service）。**当前环境 ``keyring`` 不可用**，因此回退到本地受保护的
``.env`` 文件，并在 UI 上明确标注"本地明文存储"的风险——这是用户可选项，
不是默默为之。
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
ENV_PATH = PROJECT_ROOT / ".env"

#: 明文密钥文件的环境变量名前缀（自定义配置用）
SECRET_ENV_PREFIX = "SCIWEAVER_MODEL_KEY_"

#: 密钥在环境变量中的存放方式
STORE_ENV = "env"
STORE_CREDENTIAL = "credential"

#: 本机是否具备系统凭据存储能力
_KEYRING_AVAILABLE: Optional[bool] = None


def keyring_available() -> bool:
    """本机是否有可用的系统凭据存储。"""
    global _KEYRING_AVAILABLE
    if _KEYRING_AVAILABLE is None:
        try:
            import keyring  # type: ignore

            keyring.get_keyring()
            _KEYRING_AVAILABLE = True
        except Exception:
            _KEYRING_AVAILABLE = False
    return _KEYRING_AVAILABLE


# --------------------------------------------------------------------------- #
# 掩码
# --------------------------------------------------------------------------- #


def mask_key(key: str) -> str:
    """把密钥掩码成可安全展示的形式。

    短于 8 位的一律全掩码——截断展示可能泄露过多。
    """
    text = (key or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:4]}…{text[-4:]}"


# --------------------------------------------------------------------------- #
# .env 读写
# --------------------------------------------------------------------------- #

_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def _split_env_line(line: str) -> Optional[Tuple[str, str]]:
    """拆一行 env；不是有效赋值行返回 ``None``。"""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    match = _ENV_LINE_RE.match(stripped)
    if not match:
        return None
    name = match.group(1)
    raw = match.group(2).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]
    return name, raw


def read_env_file(path: Path = ENV_PATH) -> Dict[str, str]:
    """读取 ``.env`` 里的键值对（不读系统环境变量）。"""
    if not path.exists():
        return {}
    out: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parsed = _split_env_line(line)
        if parsed:
            out[parsed[0]] = parsed[1]
    return out


def _harden_env_file(path: Path) -> None:
    """把 ``.env`` 权限收紧到仅当前用户可读写（POSIX 有效，Windows 忽略）。"""
    try:
        if os.name != "nt":
            path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def write_env_value(name: str, value: str, path: Path = ENV_PATH) -> bool:
    """把一个键值写入 ``.env``（保留其他行与注释）。"""
    if "\n" in value or "\r" in value:
        raise ValueError("密钥不得含换行符")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError(f"非法的环境变量名：{name!r}")
    lines: List[str] = []
    if path.exists():
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    replaced = False
    for index, line in enumerate(lines):
        parsed = _split_env_line(line)
        if parsed and parsed[0] == name:
            lines[index] = f"{name}={value}"
            replaced = True
            break
    if not replaced:
        lines.append(f"{name}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _harden_env_file(path)
    return True


def clear_env_value(name: str, path: Path = ENV_PATH) -> bool:
    """从 ``.env`` 里移除一个键。"""
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    kept: List[str] = []
    removed = False
    for line in lines:
        parsed = _split_env_line(line)
        if parsed and parsed[0] == name:
            removed = True
            continue
        kept.append(line)
    if removed:
        path.write_text("\n".join(kept) + "\n", encoding="utf-8")
        _harden_env_file(path)
    return removed


# --------------------------------------------------------------------------- #
# 密钥存取
# --------------------------------------------------------------------------- #


@dataclass
class SecretResult:
    """一次密钥读写的说明。"""

    ok: bool
    message: str = ""
    #: 密钥实际存在哪里
    store: str = STORE_ENV
    #: 读到的掩码值（永不返回明文）
    masked: str = ""


def env_name_for(config_id: str) -> str:
    """配置 ID → 环境变量名。"""
    safe = re.sub(r"[^A-Za-z0-9_]", "_", config_id).upper()
    return f"{SECRET_ENV_PREFIX}{safe}"


def save_secret(
    config_id: str,
    api_key: str,
    *,
    prefer_credential: bool = True,
    env_path: Optional[Path] = None,
) -> SecretResult:
    """保存密钥。

    优先系统凭据存储；不可用时落到 ``.env``（并收紧文件权限）。
    """
    api_key = (api_key or "").strip()
    if not api_key or "\n" in api_key or "\r" in api_key:
        return SecretResult(ok=False, message="密钥为空或含换行符，未保存")
    if prefer_credential and keyring_available():
        name = f"sciweaver-model-{config_id}"
        try:
            import keyring  # type: ignore

            keyring.set_password("SciWeaver", name, api_key)
            return SecretResult(
                ok=True,
                message="已保存到系统凭据存储",
                store=STORE_CREDENTIAL,
                masked=mask_key(api_key),
            )
        except Exception as exc:
            return SecretResult(ok=False, message=f"系统凭据存储写入失败：{exc}")
    target = Path(env_path) if env_path else ENV_PATH
    try:
        write_env_value(env_name_for(config_id), api_key, target)
    except OSError as exc:
        return SecretResult(ok=False, message=f"写入 .env 失败：{exc}")
    # 同步到当前进程的环境变量。
    # 项目根目录的 .env 会在启动时被 load_dotenv 注入 os.environ
    # （见 sciweaver/config.py），不同步的话本进程读到的仍是旧值。
    os.environ[env_name_for(config_id)] = api_key
    return SecretResult(
        ok=True,
        message="已保存到本地 .env（明文存储；Windows 访问权限继承目录 ACL，请妥善保护）",
        store=STORE_ENV,
        masked=mask_key(api_key),
    )


def load_secret(config_id: str, *, env_path: Optional[Path] = None) -> str:
    """读取密钥（明文，仅供发起请求用，**不要**返回给 UI 或日志）。"""
    if keyring_available():
        name = f"sciweaver-model-{config_id}"
        try:
            import keyring  # type: ignore

            value = keyring.get_password("SciWeaver", name)
            if value:
                return value
        except Exception:
            pass
    env_name = env_name_for(config_id)
    value = os.environ.get(env_name, "")
    if value:
        return value
    target = Path(env_path) if env_path else ENV_PATH
    return read_env_file(target).get(env_name, "")


def clear_secret(config_id: str, *, env_path: Optional[Path] = None) -> SecretResult:
    """清除密钥（文件、系统凭据、进程环境变量三处都清）。

    环境变量这一处不能省：项目根目录的 ``.env`` 会在启动时被
    ``load_dotenv`` 注入 ``os.environ``（见 :mod:`sciweaver.config`），
    只删文件的话密钥仍留在进程环境里——"清除密钥"就不彻底了。
    """
    messages: List[str] = []
    if keyring_available():
        try:
            import keyring  # type: ignore

            keyring.delete_password("SciWeaver", f"sciweaver-model-{config_id}")
            messages.append("已清除系统凭据")
        except Exception:
            pass
    env_name = env_name_for(config_id)
    target = Path(env_path) if env_path else ENV_PATH
    if clear_env_value(env_name, target):
        messages.append("已清除 .env 中的密钥")
    if os.environ.pop(env_name, None) is not None:
        messages.append("已清除进程环境变量")
    return SecretResult(
        ok=bool(messages),
        message="；".join(messages) if messages else "未找到可清除的密钥",
    )


def has_secret(config_id: str) -> bool:
    """是否已保存密钥（不返回明文）。"""
    return bool(load_secret(config_id))
