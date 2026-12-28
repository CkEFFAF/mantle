"""What a bot reads before it decides how a queued run uses a machine (m32 Q-02)."""

from collections.abc import Mapping
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.redaction import redact_text
from mantle.substrate.research_queue_protocol import QueueItem

from .placement import assigned
from .queue import Spare

PLANNED = (
    "mode",
    "gpus",
    "gpu_mem_gb",
    "max_per_card",
    "min_mem_gb",
    "cpus",
    "ram_gb",
    "device_id",
)
HOW = (
    "怎么定：先看同一模型正在跑的实验实际占多少显存、内存和线程，以及设备还剩多少；没有可参照的，用很短的一次运行量峰值。"
    "一般都用 auto：有空卡时独自用一张，没有空卡时显存塞得下就共卡；gpu_mem_gb 写实测峰值再加一两成，"
    "max_per_card 按单步时间会不会明显变慢来定。只有测速度这类怕干扰的才用 exclusive；统计、画图、评测指标这类不用卡的用 cpu，写 cpus 和 ram_gb。"
    "设备写着留几张卡给别人时，那几张空着也不会派实验；别人在用的卡最后才用，还要给他们的程序留出增长的显存；不要用不占卡的方式绕过去。"
    "内存常常比显存先不够，数据加载进程多的要写 ram_gb。"
)
REPLAN = (
    "队列里还有实验在等时，顺手用 research.queue 看设备余量，用 research.queue.plan 调整它们要的资源，"
    "让空出来的卡和 CPU 用起来（本地 Agent 用 python -m mantle_sdk queue room 和 queue edit）。"
    "只改资源，不改顺序，也不增减实验；这件事不用问用户。"
)


NOT_YET = " (not planned yet)"


def _gb(value: float | None) -> str:
    return "unknown" if value is None else f"{max(0.0, value):.1f} GB"


def said(resources: JsonObject) -> str:
    """The needs of one item in the words of the tool's arguments."""
    parts = [f"{key}={resources[key]}" for key in PLANNED if resources.get(key) is not None]
    ready = resources.get("workdirs")
    if isinstance(ready, dict):
        parts.append("code ready on " + " and ".join(sorted(ready)))
    return ", ".join(parts) + (
        ""
        if resources.get("gpu_mem_gb") or resources.get("mode") in ("exclusive", "cpu")
        else NOT_YET
    )


def describe(
    spares: list[Spare],
    live: list[QueueItem],
    waiting: Mapping[UUID, str],
    refs: Mapping[UUID, str],
    names: Mapping[UUID, str],
) -> str:
    lines = ["Devices that take work, and what is left on them:"]
    for spare in spares:
        room = spare.room
        cpu = "unknown" if room.cpus is None else f"{room.cpus:g} of {room.host.threads}"
        lines.append(
            f"- {names.get(spare.device_id, 'device')} ({spare.device_id}): CPU threads not "
            f"promised {cpu}; memory left {_gb(room.ram_gb)} of {_gb(room.host.ram_gb)}"
            + (f"; {room.spare} GPU(s) stay free for other people" if room.spare else "")
        )
        for card, seat in zip(spare.cards, room.seats, strict=True):
            state = "taken whole" if seat.closed else f"{seat.sharers} on it"
            state += f" ({seat.others} of other people)" if seat.others else ""
            lines.append(
                f"  GPU {card.gpu_index}: {_gb(seat.free_gb)} free of {_gb(seat.total_gb)}, "
                f"{card.util_pct}% busy, {state}; processes use "
                + (
                    ", ".join(
                        f"{float(m) / 1024:.1f} GB"
                        for p in card.processes
                        if isinstance(m := p.get("mem_mb"), int | float) and m >= 256
                    )
                    or "nothing"
                )
            )
    if not spares:
        lines.append("- none is reporting now")
    for title, states in (
        ("Running", ("dispatching", "running")),
        ("Waiting, in order", ("queued",)),
    ):
        rows = [i for i in live if i.state in states]
        lines.append(f"{title} ({len(rows)}):")
        for item in rows:
            where = f", on GPU {assigned(item)}" if assigned(item) else ""
            why = f", waits: {waiting[item.id]}" if item.id in waiting else ""
            command = redact_text(item.command).replace("\n", " ")[:240]
            lines.append(
                f"- {refs.get(item.variant_id, str(item.variant_id))} (item_id {item.id}): "
                f"{said(item.resources)}{where}{why}\n  command: {command}"
            )
    return "\n".join([*lines, HOW])
