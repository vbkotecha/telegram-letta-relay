# Telegram → Letta Agent Relay

Always-on webhook relay that receives Telegram messages and forwards them to your Letta agent.
No desktop app polling required. Runs on Railway 24/7.

## Architecture

```
Telegram message → POST /webhook → Letta agent API → response → Telegram sendMessage
```

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `BOT_TOKEN` | Yes | Telegram bot token from @BotFather |
| `LETTA_API_URL` | No | Letta API base URL (default: `https://api.letta.com`) |
| `LETTA_API_KEY` | Yes | Letta API key |
| `LETTA_AGENT_ID` | Yes | Agent ID to route messages to |
| `LETTA_CONV_ID` | No | Pin to specific conversation |
| `ALLOWED_SENDERS` | No | Comma-separated Telegram user IDs allowed to use the bot |

## Setup

1. Deploy to Railway
2. Set webhook: `curl "https://api.telegram.org/bot<TOKEN>/setWebhook?url=https://<YOUR_RAILWAY_URL>/webhook"`
3. Send a message to your bot

## Local Dev

```bash
pip install -r requirements.txt
export BOT_TOKEN=... LETTA_API_KEY=... LETTA_AGENT_ID=...
uvicorn main:app --reload
```
