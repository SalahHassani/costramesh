"""Tool metadata and profile ceilings for agents."""

from dataclasses import dataclass

from agents import agent_actions as actions


@dataclass(frozen=True)
class ToolSpec:
    description: str
    input_fields: tuple[str, ...]
    output_fields: tuple[str, ...]

    def describe(self, name):
        return {
            "id": name,
            "description": self.description,
            "input": {
                field: {"type": "string", "max_length": 4000}
                for field in self.input_fields
            },
            "output_fields": self.output_fields,
            "permission": "tool.invoke",
            "environment": "built-in text operation",
            "risk": "bounded local data processing",
            "idempotent": True,
        }


CATALOG = {
    "count_words": ToolSpec(
        actions.TOOLS["count_words"], ("text",), ("words", "characters", "lines")
    ),
    "inspect_json": ToolSpec(
        actions.TOOLS["inspect_json"], ("text",), ("valid", "type", "items")
    ),
    "compare_text": ToolSpec(
        actions.TOOLS["compare_text"], ("text", "other"), ("equal",)
    ),
}


def approved(config, requested):
    return set(requested).issubset(config.get("runtime_tools", CATALOG))


def execute(request):
    tool = CATALOG[request.tool]
    if "other" in tool.input_fields and request.other is None:
        return {"error": "A second text input is required."}
    return actions.perform(request)
