"""Google Gemini REST API model provider."""

import json
import os
import uuid
from typing import Any, Dict, List, Optional, Tuple
import httpx

from terminal_agent.providers.base import DEFAULT_MODELS, LLMMessage, LLMResponse, LLMToolCall, LLMUsage, ModelProvider


# Documented by Google for calls that have no signature, such as replayed session steps.
SKIP_SIGNATURE = "skip_thought_signature_validator"


def _build_contents(messages: List[LLMMessage]) -> List[Dict[str, Any]]:
    """Convert chat history to Gemini contents.

    Calls from one model turn must be sent together, followed by all their
    responses, even though the agent loop records them as call/response pairs.
    """
    contents: List[Dict[str, Any]] = []
    turn_id: Optional[str] = None  # turn of the latest model function call
    call_content: Optional[Dict[str, Any]] = None
    response_content: Optional[Dict[str, Any]] = None

    for m in messages:
        if m.role == "tool":
            response: Dict[str, Any] = {
                "name": m.name or "function",
                "response": {"output": m.content or ""}
            }
            # Ids starting with "call_" are local placeholders, not Gemini ids.
            if m.tool_call_id and not m.tool_call_id.startswith("call_"):
                response["id"] = m.tool_call_id
            if response_content is None:
                response_content = {"role": "user", "parts": []}
                contents.append(response_content)
            response_content["parts"].append({"functionResponse": response})
            continue

        parts: List[Dict[str, Any]] = []
        if m.content:
            parts.append({"text": m.content})

        calls = m.tool_calls or []
        same_turn = bool(calls) and turn_id is not None and calls[0].turn_id == turn_id
        for i, tc in enumerate(calls):
            call: Dict[str, Any] = {"name": tc.name, "args": tc.arguments}
            if not tc.id.startswith("call_"):
                call["id"] = tc.id
            part: Dict[str, Any] = {"functionCall": call}
            if tc.thought_signature:
                part["thoughtSignature"] = tc.thought_signature
            elif i == 0 and not same_turn:
                part["thoughtSignature"] = SKIP_SIGNATURE
            parts.append(part)

        if same_turn and call_content is not None:
            call_content["parts"].extend(parts)
            continue

        response_content = None
        turn_id = calls[0].turn_id if calls else None
        if parts:
            content = {"role": "model" if m.role == "assistant" else "user", "parts": parts}
            contents.append(content)
            call_content = content if calls else None

    return contents


class GeminiProvider(ModelProvider):
    """Google Gemini API provider."""

    def __init__(
        self,
        model_name: str = DEFAULT_MODELS["gemini"],
        api_key: Optional[str] = None,
        timeout_seconds: int = 120
    ):
        self.model_name = model_name
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "")
        self.timeout = timeout_seconds

    def check_health(self) -> Tuple[bool, str]:
        if not self.api_key:
            return False, "GEMINI_API_KEY environment variable is not set."
        return True, "Gemini credentials configured."

    def generate(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.2
    ) -> LLMResponse:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_name}:generateContent?key={self.api_key}"

        contents = _build_contents(messages)

        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": temperature
            }
        }

        if tools:
            gemini_tools = []
            for t in tools:
                fn = t.get("function", {})
                gemini_tools.append({
                    "name": fn.get("name"),
                    "description": fn.get("description"),
                    "parameters": fn.get("parameters", {})
                })
            payload["tools"] = [{"functionDeclarations": gemini_tools}]

        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(url, json=payload)
                res.raise_for_status()
                data = res.json()

                candidates = data.get("candidates", [{}])
                cand = candidates[0] if candidates else {}
                content_obj = cand.get("content", {})
                parts = content_obj.get("parts", [])

                text_content = ""
                tool_calls: List[LLMToolCall] = []
                turn_id = uuid.uuid4().hex

                for part in parts:
                    if "text" in part:
                        text_content += part["text"]
                    if "functionCall" in part:
                        fc = part["functionCall"]
                        tool_calls.append(
                            LLMToolCall(
                                id=fc.get("id") or f"call_gemini_{len(tool_calls)}",
                                name=fc.get("name", ""),
                                arguments=fc.get("args", {}),
                                thought_signature=part.get("thoughtSignature"),
                                turn_id=turn_id
                            )
                        )

                usage_meta = data.get("usageMetadata", {})
                usage = LLMUsage(
                    input_tokens=usage_meta.get("promptTokenCount", 0),
                    output_tokens=usage_meta.get("candidatesTokenCount", 0),
                    total_tokens=usage_meta.get("totalTokenCount", 0)
                )

                return LLMResponse(
                    content=text_content if text_content else None,
                    tool_calls=tool_calls,
                    finish_reason="tool_calls" if tool_calls else "stop",
                    usage=usage,
                    provider_name="gemini",
                    model_name=self.model_name
                )
        except Exception as e:
            return LLMResponse(
                content=f"[Gemini Provider Error: {e}]",
                tool_calls=[],
                finish_reason="error",
                provider_name="gemini",
                model_name=self.model_name
            )

