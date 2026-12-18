#!/usr/bin/env python3
"""
FastAPI proxy: Anthropic /v1/messages -> NVIDIA NIM chat/completions
Routes "haiku"/"nano" models to nemotron-3-nano-30b-a3b, others to nemotron-3-ultra-550b-a55b
"""

import os
import json
import uuid
import asyncio
from typing import AsyncGenerator, Optional, Dict, Any, List
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, HTTPException, Header
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, Field

# ============================================================
# Configuration
# ============================================================
NVIDIA_API_KEY = os.environ.get("NVIDIA_API_KEY")
if not NVIDIA_API_KEY:
    raise RuntimeError("NVIDIA_API_KEY environment variable not set")

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
NVIDIA_MODEL_ULTRA = "nvidia/nemotron-3-ultra-550b-a55b"
NVIDIA_MODEL_NANO = "nvidia/nemotron-3-nano-30b-a3b"

# Model routing: if model contains these, use nano
NANO_KEYWORDS = ["haiku", "nano", "fast", "small"]

# HTTP client for NVIDIA API
http_client: Optional[httpx.AsyncClient] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global http_client
    http_client = httpx.AsyncClient(
        base_url=NVIDIA_BASE_URL,
        headers={
            "Authorization": f"Bearer {NVIDIA_API_KEY}",
            "Content-Type": "application/json",
        },
        timeout=httpx.Timeout(120.0, connect=10.0),
    )
    yield
    await http_client.aclose()


app = FastAPI(title="Anthropic-to-NVIDIA Proxy", lifespan=lifespan)


# ============================================================
# Pydantic Models (Anthropic API compatible)
# ============================================================
class ToolUse(BaseModel):
    type: str = "tool_use"
    id: str
    name: str
    input: Dict[str, Any]


class ToolResult(BaseModel):
    type: str = "tool_result"
    tool_use_id: str
    content: Any
    is_error: bool = False


class Message(BaseModel):
    role: str
    content: Any  # Can be string or list of content blocks


class MessagesRequest(BaseModel):
    model: str
    messages: List[Message]
    system: Optional[str] = None
    max_tokens: int = 4096
    temperature: Optional[float] = 1.0
    top_p: Optional[float] = None
    top_k: Optional[int] = None
    stop_sequences: Optional[List[str]] = None
    stream: bool = False
    tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[Dict[str, Any]] = None
    metadata: Optional[Dict[str, Any]] = None


class ContentBlockDelta(BaseModel):
    type: str = "content_block_delta"
    index: int
    delta: Dict[str, Any]


class MessageDelta(BaseModel):
    type: str = "message_delta"
    delta: Dict[str, Any]


# ============================================================
# Helpers
# ============================================================
def route_model(model: str) -> str:
    """Route model to appropriate NVIDIA model."""
    model_lower = model.lower()
    for kw in NANO_KEYWORDS:
        if kw in model_lower:
            return NVIDIA_MODEL_NANO
    return NVIDIA_MODEL_ULTRA


def anthropic_to_nvidia_messages(messages: List[Message], system: Optional[str]) -> List[Dict[str, Any]]:
    """Convert Anthropic messages format to NVIDIA/OpenAI format."""
    nvidia_messages = []

    if system:
        nvidia_messages.append({"role": "system", "content": system})

    for msg in messages:
        role = msg.role
        content = msg.content

        if isinstance(content, str):
            nvidia_messages.append({"role": role, "content": content})
        elif isinstance(content, list):
            # Handle content blocks (text, tool_use, tool_result)
            text_parts = []
            tool_calls = []
            tool_results = []

            for block in content:
                if isinstance(block, dict):
                    block_type = block.get("type")
                    if block_type == "text":
                        text_parts.append(block.get("text", ""))
                    elif block_type == "tool_use":
                        tool_calls.append({
                            "id": block.get("id"),
                            "type": "function",
                            "function": {
                                "name": block.get("name"),
                                "arguments": json.dumps(block.get("input", {}))
                            }
                        })
                    elif block_type == "tool_result":
                        tool_results.append({
                            "role": "tool",
                            "tool_call_id": block.get("tool_use_id"),
                            "content": json.dumps(block.get("content")) if not isinstance(block.get("content"), str) else block.get("content")
                        })

            if text_parts:
                nvidia_messages.append({"role": role, "content": "\n".join(text_parts)})

            # Add tool calls as assistant message
            if tool_calls:
                nvidia_messages.append({
                    "role": "assistant",
                    "content": None,
                    "tool_calls": tool_calls
                })

            # Add tool results
            nvidia_messages.extend(tool_results)

    return nvidia_messages


def nvidia_to_anthropic_stream(chunk: Dict[str, Any], state: Dict[str, Any]) -> AsyncGenerator[str, None]:
    """Convert NVIDIA streaming chunk to Anthropic SSE format."""
    choices = chunk.get("choices", [])
    if not choices:
        return

    choice = choices[0]
    delta = choice.get("delta", {})
    finish_reason = choice.get("finish_reason")

    # Handle content
    content = delta.get("content")
    if content:
        if not state.get("text_started", False):
            # Start text block
            idx = state.get("next_idx", 0)
            yield f"event: content_block_start\ndata: {json.dumps({'type': 'content_block_start', 'index': idx, 'content_block': {'type': 'text', 'text': ''}})}\n\n"
            state["text_started"] = True
            state["text_idx"] = idx
            state["next_idx"] = idx + 1

        idx = state["text_idx"]
        yield f"event: content_block_delta\ndata: {json.dumps({'type': 'content_block_delta', 'index': idx, 'delta': {'type': 'text_delta', 'text': content}})}\n\n"

    # Handle tool calls
    tool_calls = delta.get("tool_calls", [])
    for tc in tool_calls:
        ti = tc.get("index", 0)
        if ti not in state.get("tool_idx", {}):
            # Close text block if open
            if state.get("text_started", False):
                yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': state['text_idx']})}\n\n"
                state["text_started"] = False

            idx = state.get("next_idx", 0)
            state.setdefault("tool_idx", {})[ti] = idx
            state["next_idx"] = idx + 1

            # Start tool_use block
            func = tc.get("function", {})
            yield f"event: content_block_start\ndata: {json.dumps({'type': 'content_block_start', 'index': idx, 'content_block': {'type': 'tool_use', 'id': tc.get('id', f'tool_{uuid.uuid4().hex[:8]}'), 'name': func.get('name', ''), 'input': {}}})}\n\n"

        idx = state["tool_idx"][ti]
        args = tc.get("function", {}).get("arguments")
        if args:
            yield f"event: content_block_delta\ndata: {json.dumps({'type': 'content_block_delta', 'index': idx, 'delta': {'type': 'input_json_delta', 'partial_json': args}})}\n\n"

    # Handle finish
    if finish_reason:
        # Close any open blocks
        if state.get("text_started", False):
            yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': state['text_idx']})}\n\n"
            state["text_started"] = False

        for idx in state.get("tool_idx", {}).values():
            yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n"

        stop_reason = "tool_use" if state.get("tool_idx") else "end_turn"
        yield f"event: message_delta\ndata: {json.dumps({'type': 'message_delta', 'delta': {'stop_reason': stop_reason}})}\n\n"
        yield f"event: message_stop\ndata: {json.dumps({'type': 'message_stop'})}\n\n"


# ============================================================
# Endpoints
# ============================================================
@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "ok", "service": "anthropic-nvidia-proxy"}


@app.post("/v1/messages")
async def messages(request: MessagesRequest, raw_request: Request):
    """Anthropic-compatible /v1/messages endpoint."""
    # Route to appropriate NVIDIA model
    nvidia_model = route_model(request.model)

    # Convert messages
    nvidia_messages = anthropic_to_nvidia_messages(request.messages, request.system)

    # Build NVIDIA request
    nvidia_request = {
        "model": nvidia_model,
        "messages": nvidia_messages,
        "max_tokens": request.max_tokens,
        "temperature": request.temperature,
        "stream": request.stream,
    }

    if request.top_p is not None:
        nvidia_request["top_p"] = request.top_p
    if request.top_k is not None:
        nvidia_request["top_k"] = request.top_k
    if request.stop_sequences:
        nvidia_request["stop"] = request.stop_sequences
    if request.tools:
        nvidia_request["tools"] = request.tools
        nvidia_request["tool_choice"] = request.tool_choice or "auto"

    # Make request to NVIDIA
    try:
        if request.stream:
            return StreamingResponse(
                stream_nvidia_response(nvidia_request),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                }
            )
        else:
            response = await http_client.post("/chat/completions", json=nvidia_request)
            response.raise_for_status()
            data = response.json()
            return convert_nvidia_to_anthropic(data, request.model)
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=e.response.status_code, detail=e.response.text)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def stream_nvidia_response(nvidia_request: Dict[str, Any]) -> AsyncGenerator[str, None]:
    """Stream response from NVIDIA and convert to Anthropic SSE format."""
    state = {"next_idx": 0}

    async with http_client.stream("POST", "/chat/completions", json=nvidia_request) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if not line or not line.startswith("data: "):
                continue

            raw = line[6:]  # Remove "data: "
            if raw == "[DONE]":
                break

            try:
                chunk = json.loads(raw)
                async for anthropic_chunk in nvidia_to_anthropic_stream(chunk, state):
                    yield anthropic_chunk
            except json.JSONDecodeError:
                continue


def convert_nvidia_to_anthropic(data: Dict[str, Any], original_model: str) -> Dict[str, Any]:
    """Convert NVIDIA non-streaming response to Anthropic format."""
    choice = data.get("choices", [{}])[0]
    message = choice.get("message", {})
    finish_reason = choice.get("finish_reason", "end_turn")

    content = []
    tool_calls = []

    # Text content
    text = message.get("content")
    if text:
        content.append({"type": "text", "text": text})

    # Tool calls
    for tc in message.get("tool_calls", []):
        func = tc.get("function", {})
        tool_calls.append({
            "type": "tool_use",
            "id": tc.get("id", f"tool_{uuid.uuid4().hex[:8]}"),
            "name": func.get("name", ""),
            "input": json.loads(func.get("arguments", "{}"))
        })

    # Combine content and tool calls
    if tool_calls:
        content.extend(tool_calls)

    stop_reason = "tool_use" if tool_calls else "end_turn"

    return {
        "id": f"msg_{uuid.uuid4().hex[:24]}",
        "type": "message",
        "role": "assistant",
        "model": original_model,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": data.get("usage", {}).get("prompt_tokens", 0),
            "output_tokens": data.get("usage", {}).get("completion_tokens", 0),
        }
    }


# ============================================================
# Entry point
# ============================================================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=4000)