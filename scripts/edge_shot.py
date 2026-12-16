#!/usr/bin/env python3
"""用 Edge 无头模式 + CDP 做两件事（不引入任何新依赖）：

1. ``shot``  —— 按指定宽度截整页 PNG；
2. ``probe`` —— 在真实浏览器里量布局（溢出元素、盒模型、实际字号）。

为什么不用 Playwright：项目约束是"不引入额外大型依赖"，本机也没有 playwright。
Edge 自带的 CDP 用标准库 ``urllib`` + 极简 WebSocket 客户端就能驱动。

用法::

    python scripts/edge_shot.py shot data/exports/web_editor/brand_weitu.html out.png 375
    python scripts/edge_shot.py probe data/exports/web_editor/brand_weitu.html 375
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

#: 页面里执行的探针脚本——找出所有横向溢出元素与关键盒模型
PROBE_JS = r"""
(() => {
  const vw = window.innerWidth;
  const out = {innerWidth: vw, overflow: [], boxes: {}};
  const doc = document;
  out.scrollWidth = doc.documentElement.scrollWidth;
  out.bodyScrollWidth = doc.body.scrollWidth;
  const all = doc.querySelectorAll('*');
  for (const el of all) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    if (r.right > vw + 0.5 || r.left < -0.5) {
      const cls = el.className && typeof el.className === 'string'
        ? '.' + el.className.trim().split(/\s+/).join('.') : '';
      const cs = getComputedStyle(el);
      out.overflow.push({
        sel: el.tagName.toLowerCase() + cls,
        left: +r.left.toFixed(1), right: +r.right.toFixed(1), width: +r.width.toFixed(1),
        display: cs.display, whiteSpace: cs.whiteSpace,
      });
    }
  }
  const pick = (sel) => {
    const el = doc.querySelector(sel);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {
      left: +r.left.toFixed(1), right: +r.right.toFixed(1), width: +r.width.toFixed(1),
      fontSize: cs.fontSize, lineHeight: cs.lineHeight, color: cs.color,
      background: cs.backgroundColor, display: cs.display, textAlign: cs.textAlign,
      margin: cs.margin, padding: cs.padding, letterSpacing: cs.letterSpacing,
      borderLeft: cs.borderLeftWidth + ' ' + cs.borderLeftColor,
      borderBottom: cs.borderBottomWidth + ' ' + cs.borderBottomColor,
      borderTop: cs.borderTopWidth + ' ' + cs.borderTopColor,
    };
  };
  out.boxes.h1 = pick('.container h1, h1');
  out.boxes.h2 = pick('.container h2, h2');
  out.boxes.p = pick('.container p, p');
  out.boxes.blockquote = pick('.container blockquote, blockquote');
  out.boxes.th = pick('.container table thead th, table th');
  out.boxes.container = pick('.container');
  out.boxes.body = pick('body');
  return JSON.stringify(out);
})()
"""


class _WS:
    """极简 WebSocket 客户端（只够发一条 CDP 命令、收一条结果）。"""

    def __init__(self, url: str) -> None:
        assert url.startswith("ws://"), url
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=30)
        self.sock.settimeout(30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {hostport}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        self._rest = buf.split(b"\r\n\r\n", 1)[1]

    def _recv_exact(self, n: int) -> bytes:
        while len(self._rest) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("WebSocket 提前关闭")
            self._rest += chunk
        data, self._rest = self._rest[:n], self._rest[n:]
        return data

    def send(self, payload: str) -> None:
        data = payload.encode()
        header = bytearray([0x81])
        mask = os.urandom(4)
        length = len(data)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def recv(self) -> str:
        first = self._recv_exact(2)
        opcode = first[0] & 0x0F
        length = first[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._recv_exact(8))[0]
        payload = self._recv_exact(length)
        if opcode == 0x9:  # ping -> pong
            self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
            return self.recv()
        return payload.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Edge:
    """临时拉起一个无头 Edge 实例。"""

    def __init__(self, width: int = 375, height: int = 900, port: int = 9333) -> None:
        self.binary = next((p for p in EDGE_CANDIDATES if Path(p).exists()), None)
        if not self.binary:
            raise RuntimeError("未找到 Edge/Chrome 可执行文件")
        self.width = width
        self.height = height
        self.port = port
        self.profile = Path(tempfile.mkdtemp(prefix="edge_cdp_"))
        self.proc = subprocess.Popen(
            [
                self.binary,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--no-first-run",
                "--no-default-browser-check",
                f"--remote-debugging-port={port}",
                f"--user-data-dir={self.profile}",
                f"--window-size={width},{height}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.ws: Optional[_WS] = None
        self._msg_id = 0

    def _wait_ready(self) -> Dict[str, Any]:
        for _ in range(80):
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/json/version", timeout=1
                ) as resp:
                    return json.load(resp)
            except Exception:
                time.sleep(0.25)
        raise RuntimeError("CDP 未就绪")

    def connect(self) -> None:
        self._wait_ready()
        # 必须连 **page target**——浏览器级 target 没有 Page / Runtime 域
        target_ws = None
        for _ in range(40):
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/json/list", timeout=2
                ) as resp:
                    targets = json.load(resp)
            except Exception:
                time.sleep(0.25)
                continue
            for t in targets:
                if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                    target_ws = t["webSocketDebuggerUrl"]
                    break
            if target_ws:
                break
            time.sleep(0.25)
        if not target_ws:
            raise RuntimeError("未找到可驱动的 page target")
        self.ws = _WS(target_ws)
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": self.width,
                "height": self.height,
                "deviceScaleFactor": 1,
                "mobile": False,
            },
        )

    def call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        assert self.ws is not None
        self._msg_id += 1
        msg_id = self._msg_id
        self.ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(f"{method} 失败：{msg['error']}")
                return msg.get("result", {})

    def goto(self, url: str, wait_ms: int = 1200) -> None:
        self.call("Page.navigate", {"url": url})
        time.sleep(wait_ms / 1000.0)

    def evaluate(self, expression: str) -> Any:
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if result.get("exceptionDetails"):
            raise RuntimeError(f"JS 执行异常：{result['exceptionDetails']}")
        return result.get("result", {}).get("value")

    def screenshot(self, path: Path, full_page: bool = True) -> Path:
        params: Dict[str, Any] = {"format": "png", "captureBeyondViewport": full_page}
        if full_page:
            params["clip"] = {
                "x": 0,
                "y": 0,
                "width": self.width,
                "height": _content_height(self),
                "scale": 1,
            }
        data = self.call("Page.captureScreenshot", params)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data["data"]))
        return path

    def close(self) -> None:
        if self.ws:
            self.ws.close()
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        shutil.rmtree(self.profile, ignore_errors=True)


def _content_height(edge: "Edge") -> int:
    h = edge.evaluate("document.documentElement.scrollHeight")
    return int(h or edge.height)


def cmd_shot(args: List[str]) -> int:
    src, out, width = args[0], Path(args[1]), int(args[2]) if len(args) > 2 else 375
    url = src if src.startswith("http") else "file:///" + str(Path(src).resolve()).as_posix().lstrip("/")
    edge = Edge(width=width, height=1200)
    try:
        edge.connect()
        edge.goto(url)
        path = edge.screenshot(out)
        print(f"已截图：{path}（宽 {width}px）")
    finally:
        edge.close()
    return 0


def cmd_probe(args: List[str]) -> int:
    src = args[0]
    width = int(args[1]) if len(args) > 1 else 375
    url = src if src.startswith("http") else "file:///" + str(Path(src).resolve()).as_posix().lstrip("/")
    edge = Edge(width=width, height=1200)
    try:
        edge.connect()
        edge.goto(url)
        raw = edge.evaluate(PROBE_JS)
        info = json.loads(raw) if isinstance(raw, str) else raw
        print(json.dumps(info, ensure_ascii=False, indent=2))
    finally:
        edge.close()
    return 0


def main(argv: List[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    args = argv[2:]
    if cmd == "shot":
        return cmd_shot(args)
    if cmd == "probe":
        return cmd_probe(args)
    print(f"未知命令 {cmd!r}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
