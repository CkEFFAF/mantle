"""Build a learning explanation from confirmed, in-scope links (m31 §4.13)."""

from uuid import UUID

from mantle.core.tenancy import TenantContext
from mantle.substrate.learning_protocol import LearningNotFound, LearningStore, Node

RELATIONS = {
    "pre": "先学",
    "cause": "导致",
    "part": "组成",
    "ana": "类比",
    "con": "对立",
    "ex": "例子",
}


def _name(node: Node) -> str:
    return f"{node.label}（{node.sense}）" if node.sense else node.label


async def explain_from_known(
    store: LearningStore, ctx: TenantContext, space_id: UUID | None, concept: str | None
) -> str:
    members = None
    if space_id is not None:
        if not any(s.id == space_id for s in await store.spaces(ctx)):
            raise LearningNotFound
        members = {m.node_id for m in await store.memberships(ctx, space_id)}

    wanted = (concept or "").strip().casefold()
    # Restrict the query before the store's graph page limit is applied.
    nodes = await store.nodes(ctx, ids=None if members is None else tuple(members), text=concept)
    matches = [
        node
        for node in nodes
        if any(name.strip().casefold() == wanted for name in (node.label, *node.aliases))
    ]
    if not matches:
        return "在当前范围内没有找到这个知识点。"
    if len(matches) > 1:
        return "有多个同名知识点，请指定学习空间或使用唯一的别名。"

    target = matches[0]
    # links(node_ids=...) matches either endpoint. The other end must also
    # belong to the selected space, even if the target itself is confirmed.
    neighbours = []
    for link in await store.links(ctx, statuses=("accepted",), node_ids=(target.id,)):
        other_id = link.dst if link.src == target.id else link.src
        if (
            link.status == "accepted"
            and link.verified
            and link.type in RELATIONS
            and (members is None or other_id in members)
        ):
            neighbours.append((link, other_id))
    ids = tuple(dict.fromkeys(key for _, key in neighbours))
    known = {
        node.id: node
        for node in (await store.nodes(ctx, ids=ids) if ids else [])
        if node.known_state == "confirmed"
    }
    lines = []
    for link, other_id in neighbours:
        other = known.get(other_id)
        if other is None:
            continue
        src, dst = (target, other) if link.src == target.id else (other, target)
        note = link.note or link.reason
        line = f"- {_name(src)} —{RELATIONS[link.type]}→ {_name(dst)}"
        lines.append(f"{line}（{note}）" if note else line)
        if len(lines) == 5:
            break
    if not lines:
        return f"「{_name(target)}」还没有连到你已懂的点，请先补一条联系。"
    gist = f" {target.gist}" if target.gist else ""
    return (
        f"「{_name(target)}」{gist}\n"
        + "\n".join(lines)
        + "\n只用这些联系组织讲解，不要引入新事实。"
    )
