"""检索工具层。

与 UI、模型、数据库完全解耦。每个工具只负责一件事：给定查询串 → 返回
:class:`ToolResult`。工具失败时返回 ``ok=False`` 与明确错误原因，**不抛异常打断流程**。

已实测可达的公开接口（本机网络实测，2026-12-14）：

======================  ==========================================  ==========
工具                     端点                                        状态
======================  ==========================================  ==========
``EuropePMCTool``        ``www.ebi.ac.uk/europepmc/webservices/rest``  已运行
``OpenAlexTool``         ``api.openalex.org/works``                   已运行
``CrossrefTool``         ``api.crossref.org/works``                   已运行
``WhoGhoTool``           ``ghoapi.azureedge.net/api``                 已运行
``PubMedTool``           ``eutils.ncbi.nlm.nih.gov/...``             本机不可达
``IarcTool``             ``monographs.iarc.who.int``                   本机不可达
======================  ==========================================  ==========

后两个接口按官方文档实现（真实 API，非编造），在本机网络受限时**如实报错**，
不会用假数据顶替。
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol

import requests


@dataclass
class ToolResult:
    """工具统一返回结构。"""

    ok: bool
    content: str = ""
    records: List[Dict[str, Any]] = field(default_factory=list)
    source: str = ""
    is_demo: bool = False
    error: str = ""
    http_status: Optional[int] = None
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "content": self.content,
            "records": self.records,
            "source": self.source,
            "is_demo": self.is_demo,
            "error": self.error,
            "http_status": self.http_status,
        }

    @classmethod
    def failure(cls, source: str, error: str, http_status: Optional[int] = None) -> "ToolResult":
        return cls(ok=False, source=source, error=error, http_status=http_status)

    def summary(self) -> str:
        if self.ok:
            flag = "（演示数据）" if self.is_demo else ""
            return f"{self.source}：命中 {len(self.records)} 条{flag}"
        return f"{self.source}：失败 —— {self.error}"


class ResearchTool(Protocol):
    """检索工具协议。"""

    name: str
    description: str
    source: str

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        """执行检索。"""


class HTTPClient:
    """带重试、限速与超时的 HTTP 客户端。

    ``requests.Session`` 不是线程安全的，因此这里用线程局部变量隔离会话，
    便于把多个检索并行执行。

    设计约束（2026-12-14 路线调整后收敛）：

    1. **传输方式是静态配置，不是运行时自适应**。本机网络实测发现，同一时刻：

       * ``curl``（Windows Schannel）稳定 200；
       * Python ``requests`` 默认（走 ``HTTPS_PROXY`` 指向的本地拦截代理）稳定 SSLError；
       * Python ``requests`` 直连 + 强制 P-256 曲线稳定 200。

       根因是 OpenSSL 3.5 默认在 ClientHello 里带 ML-KEM 混合密钥交换，
       部分链路（本地拦截代理、部分 CDN 边缘节点）识别不了就直接掐断握手。

       因此这里只保留**三种显式可选**的传输方式，由环境变量
       ``TOOL_TRANSPORT`` 一次性选定，**不做运行时探测与自动切换**：

       ``direct_p256``（默认，直连 + P-256 曲线）
       ``direct_default``（直连 + 默认曲线）
       ``proxy``（走环境变量代理，仅在明确需要时手动开启）

    2. **默认不走系统代理**（``trust_env=False``）。仅当 ``TOOL_TRANSPORT=proxy``
       时才启用环境代理；本项目不会去改系统代理或网络设置。

    3. **按主机限速**。Europe PMC / Crossref / OpenAlex 都有速率限制，连打会
       收到 429 / 503 / 连接超时——那不是「没检索到」，必须区别对待。

    4. **有限重试 + 单次超时 + 任务总时限**。被限流时按服务端给的 ``Retry-After``
       退避；单个工具超过总时限就明确报错，不无限重试。

    5. **绝不关闭 TLS 证书验证，不把 HTTPS 降级成 HTTP**。证书校验失败属于
       链路不可信，直接报错，不做任何「换个方式蒙混过关」的尝试。
    """

    #: 各主机的最小请求间隔（秒）。未列出的主机用 ``default_interval``。
    HOST_INTERVALS: Dict[str, float] = {
        "www.ebi.ac.uk": 2.5,
        "api.crossref.org": 1.5,
        "api.openalex.org": 1.5,
        "eutils.ncbi.nlm.nih.gov": 0.8,
        "ghoapi.azureedge.net": 0.8,
        "monographs.iarc.who.int": 1.0,
    }
    DEFAULT_HOST_INTERVAL = 1.0

    #: 各主机的单次请求超时（秒）。EBI 的 ``resultType=core`` 查询要 10~13 秒，
    #: 用默认超时必然踩线。
    HOST_TIMEOUTS: Dict[str, float] = {
        "www.ebi.ac.uk": 40.0,
        "api.crossref.org": 30.0,
        "api.openalex.org": 30.0,
        "eutils.ncbi.nlm.nih.gov": 25.0,
        "ghoapi.azureedge.net": 25.0,
        "monographs.iarc.who.int": 12.0,
    }
    DEFAULT_HOST_TIMEOUT = 20.0

    #: 各主机单次调用的总预算（秒）。限流的服务不能无限退避。
    HOST_BUDGETS: Dict[str, float] = {
        "www.ebi.ac.uk": 75.0,
        "api.crossref.org": 55.0,
        "api.openalex.org": 55.0,
        "eutils.ncbi.nlm.nih.gov": 50.0,
        "ghoapi.azureedge.net": 45.0,
        "monographs.iarc.who.int": 20.0,
    }
    DEFAULT_HOST_BUDGET = 50.0

    #: 可选的传输方式（静态配置，见类文档）。
    TRANSPORTS = ("direct_p256", "direct_default", "proxy")
    DEFAULT_TRANSPORT = "direct_p256"

    def __init__(
        self,
        *,
        timeout: int = 30,
        retries: int = 3,
        user_agent: str = "SciWeaver/0.1 (+local research assistant)",
        transport: Optional[str] = None,
        host_interval: Optional[float] = None,
    ) -> None:
        self.timeout = timeout
        self.retries = max(1, retries)
        self.user_agent = user_agent
        self.transport = self._resolve_transport(transport)
        self.host_interval = host_interval
        self._local = threading.local()
        self._host_lock = threading.Lock()
        self._last_hit: Dict[str, float] = {}

    @staticmethod
    def _resolve_transport(explicit: Optional[str]) -> str:
        """确定传输方式：显式参数 > 环境变量 > 默认。

        环境变量 ``TOOL_TRANSPORT`` 只在启动时读一次，**不会**在运行中改变行为。
        """
        if explicit:
            if explicit not in HTTPClient.TRANSPORTS:
                raise ValueError(
                    f"未知传输方式 {explicit!r}，可选：{', '.join(HTTPClient.TRANSPORTS)}"
                )
            return explicit
        env = (os.getenv("TOOL_TRANSPORT", "") or "").strip().lower()
        if env in HTTPClient.TRANSPORTS:
            return env
        return HTTPClient.DEFAULT_TRANSPORT

    # ------------------------------------------------------------------ #
    @property
    def _sessions(self) -> Dict[str, requests.Session]:
        """线程局部的会话表（每个传输方式一个）。"""
        store = getattr(self._local, "sessions", None)
        if store is None:
            store = {}
            self._local.sessions = store
        return store

    def _make_p256_context(self):
        """构造「只走 P-256 曲线」的 SSL 上下文。

        OpenSSL 3.5 默认在 ClientHello 里携带 ML-KEM 混合密钥交换，
        部分链路识别不了会直接掐断握手。限定为 P-256 可避开这一类失败。
        """
        try:
            import urllib3.util.ssl_ as ssl_util

            context = ssl_util.create_urllib3_context()
            context.set_ecdh_curve("prime256v1")
            return context
        except Exception:  # noqa: BLE001 - 拿不到就退回默认上下文
            return None

    def _session_for(self, transport: Optional[str] = None) -> requests.Session:
        """按传输方式取（并在同线程内复用）会话。"""
        transport = transport or self.transport
        store = self._sessions
        session = store.get(transport)
        if session is not None:
            return session

        session = requests.Session()
        session.headers.update({"User-Agent": self.user_agent})
        if transport == "proxy":
            session.trust_env = True
        else:
            # 直连：绕开本机拦截式代理（见类文档）。仅在明确开启时才用环境代理。
            session.trust_env = False
            if transport == "direct_p256":
                context = self._make_p256_context()
                if context is not None:
                    adapter = _SSLContextAdapter(context)
                    session.mount("https://", adapter)
        store[transport] = session
        return session

    def _interval_for(self, host: str) -> float:
        if self.host_interval is not None:
            return float(self.host_interval)
        return self.HOST_INTERVALS.get(host, self.DEFAULT_HOST_INTERVAL)

    def _timeout_for(self, host: str) -> float:
        return self.HOST_TIMEOUTS.get(host, float(self.timeout))

    def _budget_for(self, host: str) -> float:
        return self.HOST_BUDGETS.get(host, float(self.timeout) * self.retries)

    def _throttle(self, host: str) -> None:
        """保证对同一主机的相邻请求间隔不小于设定值。

        采用「预约式」实现：先占好时间槽再睡，避免并发线程同时通过检查。
        """
        interval = self._interval_for(host)
        if interval <= 0:
            return
        with self._host_lock:
            now = time.monotonic()
            last = self._last_hit.get(host, 0.0)
            earliest = last + interval
            if now < earliest:
                self._last_hit[host] = earliest  # 占位，后来的线程排到更后面
                wait = earliest - now
            else:
                self._last_hit[host] = now
                wait = 0.0
        if wait > 0:
            time.sleep(wait)

    # ------------------------------------------------------------------ #
    def _request(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        deadline: Optional[float] = None,
    ) -> requests.Response:
        """带限速、退避与总时限的 GET。

        ``deadline`` 是**本次调用**允许消耗的总墙钟秒数（含全部重试）。
        没有它时，一个被限流的工具最坏可以吃掉 ``timeout × retries`` 秒，
        六个工具串起来足以让整轮检索不可用——所以降级路径必须显式给时限。

        重试策略（不再做运行时传输方式切换）：

        * HTTP 429 → 按服务端 ``Retry-After`` 退避重试；重试耗尽则明确报错。
        * HTTP 5xx → 指数退避重试。
        * 传输层错误（连接/超时/SSL 握手）→ 指数退避重试，**证书校验失败直接报错**
          （证书不可信就不该继续试）。
        * 超过总时限 → 立即放弃并明确报错。
        """
        host = url.split("/")[2].lower() if "//" in url else ""
        started = time.monotonic()
        budget = deadline if deadline is not None else self._budget_for(host)
        host_timeout = self._timeout_for(host)
        last: Exception | None = None

        for attempt in range(self.retries):
            elapsed = time.monotonic() - started
            if elapsed >= budget:
                raise ToolHTTPError(
                    f"超过单次调用时限（{budget:.0f} 秒）：{host} {url}"
                )
            # 单次尝试的超时不能超过剩余预算

            session = self._session_for()
            self._throttle(host)
            remaining = budget - (time.monotonic() - started)
            if remaining <= 0:
                raise ToolHTTPError(f"请求预算已用尽：{host}")
            attempt_timeout = min(host_timeout, remaining)
            try:
                response = session.get(url, params=params, timeout=attempt_timeout)
                if response.status_code == 429:
                    # 被限流：按服务端指示退避
                    retry_after = response.headers.get("Retry-After")
                    try:
                        delay = float(retry_after) if retry_after else 0.0
                    except ValueError:
                        delay = 0.0
                    if delay <= 0:
                        delay = 2.0 * (2**attempt)
                    if attempt < self.retries - 1 and (
                        time.monotonic() - started + delay
                    ) < budget:
                        time.sleep(min(delay, 30.0))
                        continue
                    raise ToolHTTPError(
                        f"请求过于频繁（HTTP 429），已重试 {self.retries} 次：{host}"
                        "（公开接口有速率限制，可配置 mailto 进入 polite pool）"
                    )
                if response.status_code >= 500:
                    if attempt < self.retries - 1 and (
                        time.monotonic() - started + 1.5 * (2**attempt)
                    ) < budget:
                        time.sleep(1.5 * (2**attempt))
                        continue
                    raise ToolHTTPError(f"服务端错误 HTTP {response.status_code}")
                response.raise_for_status()
                return response
            except ToolHTTPError:
                raise
            except Exception as exc:  # noqa: BLE001
                last = exc
                if _is_certificate_error(exc):
                    # 证书校验失败 = 链路不可信，继续重试没有意义，直接如实报错
                    raise ToolHTTPError(
                        f"TLS 证书校验失败（已拒绝绕过验证）：{host} —— {exc}"
                    ) from exc
                if attempt < self.retries - 1:
                    backoff = 1.0 * (2**attempt)
                    if time.monotonic() - started + backoff >= budget:
                        break
                    time.sleep(backoff)
                continue
        raise ToolHTTPError(str(last))

    def get_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        deadline: Optional[float] = None,
    ) -> Any:
        """GET 并解析 JSON。失败抛 :class:`ToolHTTPError`。"""
        return self._request(url, params=params, deadline=deadline).json()

    def get_text(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        deadline: Optional[float] = None,
    ) -> str:
        return self._request(url, params=params, deadline=deadline).text

    def close(self) -> None:
        """关闭当前线程内的全部会话。

        注意：会话是**按线程**存放的，别的线程持有的会话不会被这里关闭，
        但它们会在各自线程结束时随 ``Session`` 对象回收。
        """
        store = getattr(self._local, "sessions", None)
        if store:
            for session in store.values():
                try:
                    session.close()
                except Exception:  # noqa: BLE001 - 关闭失败不应影响主流程
                    pass
            store.clear()


class ToolHTTPError(RuntimeError):
    """HTTP 层失败。"""


# --------------------------------------------------------------------------- #
# 传输策略辅助
# --------------------------------------------------------------------------- #


def _is_certificate_error(exc: Exception) -> bool:
    """判断是否属于「TLS 证书校验失败」。

    证书校验失败**必须**直接报错——链路本身不可信，换任何方式重试都只是
    在掩盖问题。本项目不提供关闭证书验证的开关。
    """
    if isinstance(exc, requests.exceptions.SSLError):
        text = str(exc).lower()
        return "certificate verify failed" in text or "certificate_verify_failed" in text
    return False


class _SSLContextAdapter(requests.adapters.HTTPAdapter):
    """使用自定义 SSL 上下文的适配器（用于限定加密曲线）。"""

    def __init__(self, ssl_context, **kwargs: Any) -> None:
        self._ssl_context = ssl_context
        super().__init__(**kwargs)

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> Any:  # noqa: D401
        kwargs["ssl_context"] = self._ssl_context
        return super().init_poolmanager(*args, **kwargs)


def format_records_for_llm(records: List[Dict[str, Any]], limit: int = 40, *, max_field_chars: int = 600) -> str:
    """把结构化记录拼成给模型阅读的紧凑文本。"""
    if not records:
        return "（无记录）"
    lines: List[str] = []
    for idx, record in enumerate(records[:limit], start=1):
        parts: List[str] = []
        for key in (
            "title",
            "authors",
            "journal",
            "year",
            "doi",
            "pmid",
            "source",
            "url",
            "classification", "official_excerpt", "pub_type", "pmcid",
            "abstract",
            "snippet",
            "degraded", "is_retracted", "fulltext_excerpt", "fulltext_locator",
        ):
            value = record.get(key)
            if value:
                text = str(value).strip()
                if len(text) > max_field_chars:
                    text = text[:max_field_chars] + "…"
                parts.append(f"{key}: {text}")
        lines.append(f"[{idx}] " + " | ".join(parts))
    if len(records) > limit:
        lines.append(f"（另有 {len(records) - limit} 条未展开）")
    return "\n".join(lines)
