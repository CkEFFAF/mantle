from mantle_plugin import Context, Plugin, on_event, record_schema, tool
from pydantic import BaseModel


@record_schema("greeting", version=1)
class Greeting(BaseModel):
    text: str


@tool("hello.greet", action_class="record.write")
async def greet(ctx: Context, name: str) -> str:
    message = Greeting(text=f"Hello, {name}!")
    await ctx.records.put("greeting", "latest", message.model_dump(mode="json"))
    return message.text


@on_event("run.ended")
async def finished(ctx: Context, event: dict[str, str]) -> None:
    await ctx.storage.put("last_run", event["id"])


plugin = Plugin(Greeting, greet, finished)
