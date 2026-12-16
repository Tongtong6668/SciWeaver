"""共享模型端点安全边界。"""
from urllib.parse import urlsplit


def is_loopback_http(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    except ValueError:
        return False


def validate_endpoint(url: str) -> str:
    try:
        parsed = urlsplit(url.strip())
        _ = parsed.port
        valid = (parsed.hostname and not parsed.username and not parsed.password
                 and not parsed.query and not parsed.fragment and not any(c.isspace() for c in url)
                 and "\\" not in url and (parsed.scheme == "https" or is_loopback_http(url)))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("模型地址必须是 HTTPS 或本机回环 HTTP，不允许 URL 内含凭据、查询参数或片段")
    return url.strip().rstrip("/")
