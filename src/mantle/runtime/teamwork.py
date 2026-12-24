"""Several named bots do one thing together: when, and what each is told (0022)."""

import re
from datetime import datetime
from uuid import UUID

from mantle.substrate.bots_protocol import Bot
from mantle.substrate.conversations_protocol import Message
from mantle.substrate.tasks_protocol import Task
from mantle.substrate.teams_protocol import TOGETHER, Team, is_merge

from .group_chat import Mentions
from .tools import HANDOFF

_APART = re.compile(
    r"各自|各说|各抒|各写|各做|各给|分别(?:说|谈|讲|回答|评价|给出|发表|写|做)"
    r"|(?:都|每人|每位|每个人|大家|你们).{0,6}"
    r"(?:说说|谈谈|聊聊|怎么看|看法|意见|观点|想法|建议|投票|选哪|选一)"
    r"|\b(?:each of you|separately|independently)\b",
    re.IGNORECASE,
)


def wants_team(message: Message, asked: Mentions, words: str) -> bool:
    """One piece of work for all, or the same question to each. The user's choice comes first."""
    chosen = message.provenance.get(TOGETHER)
    if isinstance(chosen, bool):
        return chosen
    return not asked.everyone and _APART.search(words) is None


def _where(team: Team, part: Task, now: datetime) -> str:
    own = [task for task in team.active if team.part_of(task) == part]
    late = {task.id for task in team.held_up(now)}
    if own:
        waiting = next((task for task in own if task.status == "waiting"), None)
        if waiting is None:
            return "working"
        held = " for a while" if waiting.id in late else ""
        return f"waiting for {waiting.waiting_on}{held}"
    return "handed back" if part in team.told else part.status


def team_note(bot: Bot, team: Team, task: Task, members: list[Bot], now: datetime) -> str:
    """What a bot needs to know about the team it works in. Empty once the team is stopped."""
    names: dict[UUID, str] = {member.id: f"{member.name} (@{member.slug})" for member in members}
    if team.stopped:
        return ""
    lead = names.get(team.lead, "the lead")
    if bot.id != team.lead:
        return (
            f"You are part of a team led by {lead}. Do only the part you were given, with your own "
            "tools and permissions. Your last message goes back to the lead by itself, so make it "
            "the full result: what you found or made, where it is saved, and what is missing or "
            "uncertain. Do not address the user with a summary of the whole, and do not hand the "
            "part back with a tool."
        )
    others = ", ".join(names[key] for key in team.members if key != bot.id and key in names)
    out = "\n".join(
        f"- {names.get(part.bot_id, 'a former member')}: {part.title[:120]} "
        f"({_where(team, part, now)})"
        for part in team.parts
    )
    state = f"\nParts so far:\n{out}" if out else ""
    if is_merge(task):
        return (
            f"You lead this team: {others}. This is the moment to check and merge. Compare the "
            "parts with each other and with the request, settle contradictions, and give the user "
            "ONE finished result rather than a list of who did what. Where a part failed or is "
            "held up, decide: give it to someone else, do it yourself, or say plainly what is "
            f"missing. Hand out more with {HANDOFF} only when the result needs it; you are then "
            f"woken once more.{state}"
        )
    if team.parts:
        return (
            f"You lead this team: {others}. The user added something while the work goes on or "
            "after it. Answer it, or pass on what changes someone's part. You are woken once when "
            f"everyone has handed back: do not wait for them or redo their parts.{state}"
        )
    return (
        f"You lead a team for this request: {others}. The user asked for one result from all of "
        "you, not for separate answers.\n"
        "1. First tell the user in a few lines who does what, and who needs whose result.\n"
        f"2. Hand out with {HANDOFF} every part that can start now, all in this turn, so that they "
        "run at the same time. Give each bot what it is good at, everything it needs to know, and "
        "the form you need the result in. Hand out a part that builds on another one only when "
        "you have that result.\n"
        "3. Do a part yourself in this turn as well, if one suits you.\n"
        "4. Then stop. You are woken once when everyone has handed back, with all results, and "
        "merge them then. Do not wait, ask how far they are, or finish the whole alone.\n"
        "If the request is too small to split, or follows up what you did, do it yourself."
    )
