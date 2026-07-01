"""Telegram-Letta Relay: webhook -> background task -> agent -> reply"""
import os, json, asyncio, httpx
from fastapi import FastAPI, Request, Response, BackgroundTasks

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
LETTA_API_URL = os.environ.get("LETTA_API_URL", "https://api.letta.com")
LETTA_API_KEY = os.environ.get("LETTA_API_KEY", "")
LETTA_AGENT_ID = os.environ.get("LETTA_AGENT_ID", "")
ALLOWED_SENDERS = set(s.strip() for s in os.environ.get("ALLOWED_SENDERS", "").split(",") if s.strip())

app = FastAPI(title="Telegram-Letta Relay")

async def tg_send(chat_id, text):
    async with httpx.AsyncClient(timeout=60) as c:
        for chunk in [text[i:i+4000] for i in range(0, len(text), 4000)]:
            await c.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", json={"chat_id": chat_id, "text": chunk, "parse_mode": "HTML"})
            if len(text) > 4000: await asyncio.sleep(0.3)

async def typing_loop(chat_id, stop):
    async with httpx.AsyncClient(timeout=10) as c:
        while not stop.is_set():
            try: await c.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendChatAction", json={"chat_id": chat_id, "action": "typing"})
            except: pass
            await asyncio.sleep(4)

async def call_agent(text):
    headers = {"Authorization": f"Bearer {LETTA_API_KEY}", "Content-Type": "application/json"}
    payload = {"messages": [{"role": "user", "content": [{"type": "text", "text": text}]}], "stream": False}
    url = f"{LETTA_API_URL}/v1/agents/{LETTA_AGENT_ID}/messages"
    async with httpx.AsyncClient(timeout=300) as c:
        r = await c.post(url, headers=headers, json=payload)
        if r.status_code != 200: return f"Agent error ({r.status_code})"
        d = r.json()
        msgs = d.get("messages", []) if isinstance(d, dict) else d
        if not msgs and isinstance(d, dict): msgs = d.get("steps", [])
        out = []
        for m in msgs:
            if not isinstance(m, dict): continue
            if m.get("message_type") == "assistant_message":
                ct = m.get("content", "")
                if isinstance(ct, str) and ct.strip(): out.append(ct)
                elif isinstance(ct, list):
                    for i in ct:
                        if isinstance(i, dict) and i.get("type") == "text": out.append(i["text"])
                        elif isinstance(i, str): out.append(i)
        return "\n".join(out) if out else "No response from agent."

async def process(chat_id, text, name, sid):
    stop = asyncio.Event()
    task = asyncio.create_task(typing_loop(chat_id, stop))
    try:
        resp = await call_agent(text)
    except Exception as e:
        resp = f"Agent failed: {str(e)[:100]}"
    finally:
        stop.set(); task.cancel()
        try: await task
        except: pass
    await tg_send(chat_id, resp)

@app.get("/health")
async def health():
    return {"status": "ok", "service": "telegram-letta-relay"}

@app.get("/")
async def root():
    return {"service": "telegram-letta-relay"}

@app.post("/webhook")
async def webhook(request: Request, background_tasks: BackgroundTasks):
    try: body = await request.json()
    except: return Response(status_code=400)
    msg = body.get("message")
    if not msg: return Response(status_code=200)
    cid = msg.get("chat", {}).get("id")
    s = msg.get("from", {})
    sid = str(s.get("id", ""))
    name = s.get("first_name", s.get("username", "Unknown"))
    text = msg.get("text", "")
    if not text: return Response(status_code=200)
    if ALLOWED_SENDERS and sid not in ALLOWED_SENDERS:
        await tg_send(cid, "Unauthorized.")
        return Response(status_code=200)
    background_tasks.add_task(process, cid, text, name, sid)
    return Response(status_code=200)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
