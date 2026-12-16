"""后台任务的统一状态取值与取消异常。

状态只允许以下 7 种，且**一律来自 runs 表的真实记录**——
不根据"页面有没有打开"去推断任务是否还在跑。
"""

from __future__ import annotations

class TaskCancelled(Exception):
    """用户请求取消任务。在安全检查点抛出，用于停止后续模型调用。"""


#: 等待执行（已入队，还没轮到）
STATUS_QUEUED = "queued"
#: 执行中
STATUS_RUNNING = "running"
#: 已完成，待人工审核
STATUS_DONE = "done"
#: 需要修改（审核未通过 / 预算或请求次数耗尽）
STATUS_NEEDS_REVISION = "needs_revision"
#: 已取消（用户主动取消）
STATUS_CANCELLED = "cancelled"
#: 执行失败
STATUS_FAILED = "failed"
#: 运行中断（程序重启等导致执行器消失）
STATUS_INTERRUPTED = "interrupted"

STATUS_LABELS = {
    STATUS_QUEUED: "等待执行",
    STATUS_RUNNING: "执行中",
    STATUS_DONE: "已完成，待人工审核",
    STATUS_NEEDS_REVISION: "需要修改",
    STATUS_CANCELLED: "已取消",
    STATUS_FAILED: "执行失败",
    STATUS_INTERRUPTED: "运行中断",
}

#: 活跃（还在推进）的状态
ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

#: 兼容旧记录里的历史取值（V0.4 之前的 runs 表）
_LEGACY_LABELS = {
    "incomplete": "需要修改（未完成正式审核）",
    "running": "执行中",
    "done": "已完成，待人工审核",
}


def status_label(status: str) -> str:
    """把 status 转成中文标签；未知值原样返回。"""
    if status in STATUS_LABELS:
        return STATUS_LABELS[status]
    return _LEGACY_LABELS.get(status, status or "未知")


def is_active(status: str) -> bool:
    return status in ACTIVE_STATUSES


#: 草稿（历史稿件）的两种人工审核状态——**绝不**自动标记为已发布
DRAFT_STATUS_PENDING = "待人工审核"
DRAFT_STATUS_REVISE = "待修改"
