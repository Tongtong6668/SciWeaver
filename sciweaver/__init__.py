"""SciWeaver · 科普内容创作与微信公众号智能排版系统。

分层约定（详见 docs/ARCHITECTURE.md）：

    ui/app.py  ->  pipeline/  ->  agents/  ->  tools/ , llm/ , knowledge/
                                rendering/  (独立、确定性)

任何上层模块都不得直接 import ``openai`` 或 ``hello_agents``；
模型访问必须经由 :mod:`sciweaver.llm.client` 的 ``LLMClient`` 协议。
"""

from __future__ import annotations

__version__ = "0.1.0"
__all__ = ["__version__"]
