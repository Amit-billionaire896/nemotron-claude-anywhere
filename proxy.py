#!/usr/bin/env python3
"""
FastAPI proxy translating Anthropic /v1/messages to NVIDIA NIM
Routes "haiku"/"nano" models to nvidia/nemotron-3-nano-30b-a3b
Other models to nvidia/nemotron-3-ultra-550b-a55b
"""
import os
import json
import uuid
import httpx
from typing import AsyncGenerator, Optional
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel
from contextlib import asynccontextmanager

# Configuration
NVIDIA_API_KEY = os.environ.get("NVIDIA_API_KEY")
if not NVIDIA_API_KEY:
    raise RuntimeError("NVIDIA_API_KEY environment variable not set")

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODEL_ULTRA = "nvidia/nemotron-3-ultra-550b-a55b"
MODEL_NANO = "nvidia/nemotron-3-nano-30b-a3b"

# HTTP client
http_client: Optional[httpx.AsyncClient] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global http_client
    http_client = httpx.AsyncClient(timeout=httpx.Timeout(300.0))
    yield
    await http_client.aclose()


app = FastAPI(title="Anthropic-to-NVIDIA Proxy", lifespan=lifespan)


class Message(BaseModel):
    role: str
    content: str


class AnthropicRequest(BaseModel):
    model: str
    messages: list[Message]
    system: Optional[str] = None
    max_tokens: int = 4096
    temperature: Optional[float] = 1.0
    stream: bool = False
    tools: Optional[list] = None
    tool_choice: Optional[dict] = None


def select_nvidia_model(model: str) -> str:
    """Route haiku/nano models to nano, others to ultra"""
    model_lower = model.lower()
    if "haiku" in model_lower or "nano" in model_lower:
        return MODEL_NANO
    return MODEL_ULTRA


def convert_messages_to_nvidia(messages: list[Message], system: Optional[str]) -> list[dict]:
    """Convert Anthropic messages format to NVIDIA chat format"""
    nvidia_messages = []

    if system:
        nvidia_messages.append({"role": "system", "content": system})

    for msg in messages:
        role = msg.role
        if role == "assistant":
            role = "assistant"
        elif role == "user":
            role = "user"
        else:
            role = "user"

        nvidia_messages.append({"role": role, "content": msg.content})

    return nvidia_messages


async def stream_nvidia_response(
    nvidia_model: str,
    messages: list[dict],
    max_tokens: int,
    temperature: float,
    tools: Optional[list] = None
) -> AsyncGenerator[str, None]:
    """Stream response from NVIDIA NIM and convert to Anthropic SSE format"""

    payload = {
        "model": nvidia_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }

    if tools:
        # Convert Anthropic tools to NVIDIA function calling format
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {NVIDIA_API_KEY}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }

    text_started = False
    text_idx = 0
    next_idx = 0
    tool_idx = {}

    async with http_client.stream("POST", NVIDIA_BASE_URL, json=payload, headers=headers) as response:
        if response.status_code != 200:
            error_text = await response.aread()
            yield f"event: error\ndata: {json.dumps({'type': 'error', 'error': {'type': 'api_error', 'message': f'NVIDIA API error: {response.status_code} - {error_text.decode()}'}})}\n\n"
            return

        async for line in response.aiter_lines():
            if not line or not line.startswith("data: "):
                continue

            raw = line[6:].strip()
            if raw == "[DONE]":
                break

            try:
                data = json.loads(raw)
                delta = data.get("choices", [{}])[0].get("delta", {})

                # Handle text content
                if delta.get("content"):
                    if not text_started:
                        yield f"event: content_block_start\ndata: {json.dumps({'type': 'content_block_start', 'index': next_idx, 'content_block': {'type': 'text', 'text': ''}})}\n\n"
                        text_idx = next_idx
                        next_idx += 1
                        text_started = True

                    yield f"event: content_block_delta\ndata: {json.dumps({'type': 'content_block_delta', 'index': text_idx, 'delta': {'type': 'text_delta', 'text': delta['content']}})}\n\n"

                # Handle tool calls
                for tc in delta.get("tool_calls") or []:
                    ti = tc["index"]
                    if ti not in tool_idx:
                        if text_started:
                            yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': text_idx})}\n\n"
                            text_started = False

                        tool_idx[ti] = next_idx
                        func = tc.get("function", {})
                        yield f"event: content_block_start\ndata: {json.dumps({'type': 'content_block_start', 'index': next_idx, 'content_block': {'type': 'tool_use', 'id': tc.get('id', f'tool_{uuid.uuid4().hex[:8]}'), 'name': func.get('name', ''), 'input': {}}})}\n\n"
                        next_idx += 1

                    if tc.get("function", {}).get("arguments"):
                        yield f"event: content_block_delta\ndata: {json.dumps({'type': 'content_block_delta', 'index': tool_idx[ti], 'delta': {'type': 'input_json_delta', 'partial_json': tc['function']['arguments']}})}\n\n"

            except json.JSONDecodeError:
                continue
            except Exception:
                continue

        # Close any open blocks
        if text_started:
            yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': text_idx})}\n\n"

        for idx in tool_idx.values():
            yield f"event: content_block_stop\ndata: {json.dumps({'type': 'content_block_stop', 'index': idx})}\n\n"

        # Message delta
        stop_reason = "tool_use" if tool_idx else "end_turn"
        yield f"event: message_delta\ndata: {json.dumps({'type': 'message_delta', 'delta': {'stop_reason': stop_reason}, 'usage': {'output_tokens': 0}})}\n\n"

        # Message stop
        yield f"event: message_stop\ndata: {json.dumps({'type': 'message_stop'})}\n\n"


async def non_stream_nvidia_response(
    nvidia_model: str,
    messages: list[dict],
    max_tokens: int,
    temperature: float,
    tools: Optional[list] = None
) -> dict:
    """Get non-streaming response from NVIDIA NIM and convert to Anthropic format"""

    payload = {
        "model": nvidia_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }

    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {NVIDIA_API_KEY}",
        "Content-Type": "application/json",
    }

    response = await http_client.post(NVIDIA_BASE_URL, json=payload, headers=headers)

    if response.status_code != 200:
        raise HTTPException(status_code=response.status_code, detail=f"NVIDIA API error: {response.text}")

    data = response.json()
    choice = data.get("choices", [{}])[0]
    message = choice.get("message", {})

    content_blocks = []
    content_idx = 0

    # Text content
    if message.get("content"):
        content_blocks.append({
            "type": "text",
            "text": message["content"]
        })
        content_idx += 1

    # Tool calls
    for tc in message.get("tool_calls") or []:
        func = tc.get("function", {})
        content_blocks.append({
            "type": "tool_use",
            "id": tc.get("id", f"tool_{uuid.uuid4().hex[:8]}"),
            "name": func.get("name", ""),
            "input": json.loads(func.get("arguments", "{}"))
        })
        content_idx += 1

    stop_reason = "tool_use" if message.get("tool_calls") else "end_turn"

    return {
        "id": f"msg_{uuid.uuid4().hex[:24]}",
        "type": "message",
        "role": "assistant",
        "content": content_blocks,
        "model": nvidia_model,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": data.get("usage", {}).get("prompt_tokens", 0),
            "output_tokens": data.get("usage", {}).get("completion_tokens", 0)
        }
    }


@app.get("/health")
async def health():
    """Health check endpoint"""
    return {"status": "ok", "models": {"ultra": MODEL_ULTRA, "nano": MODEL_NANO}}


@app.post("/v1/messages")
async def messages(request: Request):
    """Anthropic-compatible /v1/messages endpoint"""
    try:
        body = await request.json()
        req = AnthropicRequest(**body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid request: {e}")

    # Select NVIDIA model
    nvidia_model = select_nvidia_model(req.model)

    # Convert messages
    nvidia_messages = convert_messages_to_nvidia(req.messages, req.system)

    # Handle streaming vs non-streaming
    if req.stream:
        return StreamingResponse(
            stream_nvidia_response(
                nvidia_model,
                nvidia_messages,
                req.max_tokens,
                req.temperature or 1.0,
                req.tools
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            }
        )
    else:
        result = await non_stream_nvidia_response(
            nvidia_model,
            nvidia_messages,
            req.max_tokens,
            req.temperature or 1.0,
            req.tools
        )
        return JSONResponse(content=result)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=4000)