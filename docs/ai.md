# HomeCMDB and AI assistants

HomeCMDB works with AI in three ways. All of them only read: no AI can
change anything in HomeCMDB or on your devices through HomeCMDB.

## 1. Ask AI in the panel

Open a problem, choose **Investigate**, pick an AI and choose **Ask AI**.
Every AI that is set up in Home Assistant as an *AI Task* entity or a
*conversation agent* appears in the list: Anthropic (Claude), OpenAI,
Google Gemini, a local Ollama, and others. If an AI Task entity fails, the
conversation agent of the same integration is tried, and the panel says
which one answered. An error from the AI is shown as it is.

Note: Home Assistant's Anthropic integration needs an API key from the
Anthropic Console, which is billed per use and separate from a Claude.ai
subscription.

## 2. Copy for Claude (or any AI chat)

**Copy for Claude** under *Investigate* puts the problem with its context
(the device, what it depends on, recent changes, earlier problems, the
usual checks) on the clipboard. Paste it in the Claude app, or any other
AI chat. Over plain http browsers do not always allow copying; the text is
then shown so you can copy it by hand.

## 3. Claude (or another AI app) reads HomeCMDB itself (MCP)

HomeCMDB adds a read-only tool set to Home Assistant's LLM API, named
**HomeCMDB (read only)**, with four tools:

| Tool | What it returns |
| --- | --- |
| `homecmdb_list_problems` | Open problems, most important first, optionally of one device |
| `homecmdb_investigate_problem` | The full context of one problem and the usual checks |
| `homecmdb_find_devices` | Devices by name, IP, MAC, hostname, maker, model, area or class |
| `homecmdb_get_device` | One device with its relations, problems and recent changes |

Home Assistant's own **Model Context Protocol Server** integration offers
these tools to AI apps that speak MCP, such as Claude (web, desktop and
mobile apps, also on a Pro subscription), so you can ask Claude things
like "which devices are offline and why?".

To connect Claude:

1. In Home Assistant, set up the *Model Context Protocol Server*
   integration (Settings → Devices & services → Add integration), or
   enable it under Settings → System → AI. Make sure the HomeCMDB tool
   set is exposed (it is when *Expose all AI tools* is on; otherwise select
   *HomeCMDB (read only)*). Turning on *Read-only* is fine: HomeCMDB's
   tools only read.
2. Copy the MCP URL (it ends in `/api/mcp`). Claude connects from the
   internet, so Home Assistant must be reachable over https from outside
   (for example with Home Assistant Cloud, DuckDNS with a certificate, or
   a tunnel).
3. In Claude, open Settings → Connectors → **Add custom connector**. Name
   it *Home Assistant* and paste the URL. Choose *Sign in now* and *Use
   Claude's published identity* as OAuth client, then **Connect** and log
   in to Home Assistant.
4. In a chat, turn the connector on and ask your question.

Conversation agents in Home Assistant itself can use the same tools:
in the agent's options, under *Control Home Assistant*, select
*HomeCMDB (read only)*.

See Home Assistant's
[Model Context Protocol Server documentation](https://www.home-assistant.io/integrations/mcp_server/)
for the current steps; menu names change between versions.
