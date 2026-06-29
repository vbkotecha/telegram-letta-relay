"""
Telegram → Letta Agent Relay
Receives Telegram webhooks, forwards to Letta agent API, sends response back.
Always-on via Railway. No desktop app polling needed.
"""

import os
import json
import asyncio
import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

# === CONFIG (from env vars) ===
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
LETTA_API_URL = os.environ.get("LETTA_API_URL", "https://api.letta.com")
LETTA_API_KEY = os.environ.get("LETTA_API_KEY", "")
LETTA_AGENT_ID = os.environ.get("LETTA_AGENT_ID", "")
LETTA_CONV_ID = os.environ.get("LETTA_CONV_ID", "")  # optional: pin to a conversation
ALLOWED_SENDERS = set(
    s.strip() for s in os.environ.get("ALLOWED_SENDERS", "").split(",") if s.strip()
)

app = FastAPI(title="Telegram-Letta Relay")


async def send_telegram_message(chat_id: int, text: str):
    """Send a message back to the Telegram user."""
    async with httpx.AsyncClient(timeout=60) as client:
        # Telegram has a 4096 char limit per message
        # Split long responses into chunks
        chunks = [text[i:i+4000] for i in range(0, len(text), 4000)]
        for chunk in chunks:
            await client.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": chunk,
                    "parse_mode": "HTML",
                },
            )
            if len(chunks) > 1:
                await asyncio.sleep(0.3)  # avoid rate limits


async def send_to_letta(message_text: str, sender_name: str) -> str:
    """Send message to Letta agent and get the response."""
    headers = {
        "Authorization": f"Bearer {LETTA_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "message": message_text,
        "role": "user",
    }

    # Build URL — use /messages if conversation pinned, else /agents/{id}/messages
    if LETTA_CONV_ID:
        url = f"{LETTA_API_URL}/v1/agents/{LETTA_AGENT_ID}/messages"
        payload["stream"] = False
        payload.pop("stream", None)
        # Use conversation endpoint
        url = f"{LETTA_API_URL}/v1/conversations/{LETTA_CONV_ID}/messages"
    else:
        url = f"{LETTA_API_URL}/v1/agents/{LETTA_AGENT_ID}/messages"

    payload["stream"] = False

    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(url, headers=headers, json=payload)

        if resp.status_code != 200:
            print(f"[ERROR] Letta API returned {resp.status_code}: {resp.text}")
            return f"⚠️ Agent error ({resp.status_code}). Check relay logs."

        data = resp.json()
        print(f"[DEBUG] Letta response keys: {list(data.keys()) if isinstance(data, dict) else type(data)}")

        # Parse Letta response format
        agent_messages = []
        if isinstance(data, list):
            for msg in data:
                if isinstance(msg, dict) and msg.get("message_type") == "assistant_message":
                    content = msg.get("content", "")
                    if isinstance(content, list):
                        for item in content:
                            if isinstance(item, dict) and item.get("type") == "text":
                                agent_messages.append(item["text"])
                            elif isinstance(item, str):
                                agent_messages.append(item)
                    elif isinstance(content, str):
                        agent_messages.append(content)
        elif isinstance(data, dict):
            # Single response object
            steps = data.get("steps", [])
            for step in steps:
                if isinstance(step, dict):
                    if step.get("message_type") == "assistant_message":
                        content = step.get("content", "")
                        if isinstance(content, str):
                            agent_messages.append(content)
                        elif isinstance(content, list):
                            for item in content:
                                if isinstance(item, dict) and item.get("type") == "text":
                                    agent_messages.append(item["text"])

            # Fallback: check for direct content
            if not agent_messages:
                content = data.get("content", data.get("message", ""))
                if content:
                    agent_messages.append(str(content))

        full_response = "\n".join(agent_messages) if agent_messages else "⚠️ No response from agent."
        return full_response


@app.get("/health")
async def health():
    return {"status": "ok", "service": "telegram-letta-relay"}


@app.get("/")
async def root():
    return {"service": "telegram-letta-relay", "health": "/health", "webhook": "/webhook"}


@app.post("/webhook")
async def telegram_webhook(request: Request):
    """Receive Telegram updates and relay to Letta agent."""
    try:
        body = await request.json()
        print(f"[WEBHOOK] Received: {json.dumps(body)[:500]}")
    except Exception as e:
        print(f"[ERROR] Failed to parse webhook body: {e}")
        return Response(status_code=400)

    # Extract message
    message = body.get("message")
    if not message:
        # Could be callback_query, edited_message, etc.
        print("[WEBHOOK] No message field, ignoring")
        return Response(status_code=200)

    chat_id = message.get("chat", {}).get("id")
    sender = message.get("from", {})
    sender_id = str(sender.get("id", ""))
    sender_name = sender.get("first_name", sender.get("username", "Unknown"))
    text = message.get("text", "")

    if not text:
        print("[WEBHOOK] No text in message, ignoring")
        return Response(status_code=200)

    # Authorization check
    if ALLOWED_SENDERS and sender_id not in ALLOWED_SENDERS:
        print(f"[BLOCKED] Sender {sender_id} ({sender_name}) not in allowlist")
        await send_telegram_message(chat_id, "⛔ Unauthorized. This bot is private.")
        return Response(status_code=200)

    print(f"[RELAY] {sender_name} ({sender_id}): {text[:100]}")

    # Send typing indicator
    async with httpx.AsyncClient(timeout=10) as client:
        await client.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendChatAction",
            json={"chat_id": chat_id, "action": "typing"},
        )

    # Forward to Letta agent
    try:
        response_text = await send_to_letta(text, sender_name)
        print(f"[RELAY] Agent response length: {len(response_text)} chars")
    except Exception as e:
        print(f"[ERROR] Letta API call failed: {e}")
        response_text = f"⚠️ Agent connection failed: {str(e)[:100]}"

    # Send response back to Telegram
    await send_telegram_message(chat_id, response_text)

    return Response(status_code=200)


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
