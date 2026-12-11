"""A stand-in for Bedrock that replays a fixed conversation, so the real Strands agent loop (tool calls, spans,
token accounting) can run in CI without a cloud account. It emits the same stream events Bedrock's Converse API does.
"""
import json

from strands.models.model import Model


class ScriptedModel(Model):
    """turns: list of {"tool": name, "input": {...}} or {"text": "..."}, played in order, one per model call."""

    def __init__(self, turns, usage=(812, 41), model_id="scripted-nova-lite"):
        self.turns, self.calls, self.usage, self.config = list(turns), 0, usage, {"model_id": model_id}

    def update_config(self, **cfg):
        self.config.update(cfg)

    def get_config(self):
        return self.config

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        raise NotImplementedError
        yield  # pragma: no cover

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        turn = self.turns[min(self.calls, len(self.turns) - 1)]
        self.calls += 1
        yield {"messageStart": {"role": "assistant"}}
        if "tool" in turn:
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": f"t{self.calls}", "name": turn["tool"]}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(turn.get("input", {}))}}}}
            yield {"contentBlockStop": {}}
            stop = "tool_use"
        else:
            yield {"contentBlockDelta": {"delta": {"text": turn["text"]}}}
            yield {"contentBlockStop": {}}
            stop = "end_turn"
        yield {"messageStop": {"stopReason": stop}}
        i, o = self.usage
        yield {"metadata": {"usage": {"inputTokens": i, "outputTokens": o, "totalTokens": i + o},
                            "metrics": {"latencyMs": 120}}}
