# AI access: MCP, Settings and Chat

Status: approved and built.

## Why

Let an owner ask any AI app about their printer and filament, and let it add things to the inventory, safely, at home
or over the internet. It should be a main feature of Bambu-Run, easy to switch on, and able to work next to the tools
of other apps.

The whole feature comes in three steps. This document covers the first two.

1. **MCP and Settings**: outside AI apps can connect.
2. **Chat**: a chat page inside Bambu-Run, with history and export, using the owner's own AI API key.
3. **More connections**: OAuth sign-in for apps that need it, and outside MCP servers inside the chat.

## Goals

- One address, `/mcp`, served by the web app that already runs.
- Reads everything about printers and filament, except what is on the hidden list.
- Adds types, colors, spools, stock and charts, with the same checks as the pages.
- A Settings page to switch MCP on or off and to manage access keys.
- Another Django app adds its own tools with one line in settings.

## Not in this step

- OAuth sign-in, and outside MCP servers inside the chat (step 3).
- Editing, deleting or controlling the printer.
- Raw SQL.
- A `stdio` server. AI apps that can only start a local program need a bridge.

It would be a failure if an install becomes reachable without a key, if an upgrade switches MCP on by itself, or if the
AI gives different numbers from the pages.

## Approaches

| | For | Against |
|---|---|---|
| **A view in the web app (chosen)** | No extra server, port or package. Python 3.9 works. Settings can control it | About 120 lines of protocol code to keep up to date |
| Repair the separate MCP server | Least change | Second process and port, Python 3.10+, hard to control from a page |
| A view that uses an MCP library | Less protocol code | Python 3.10+, many more packages |

MCP version 2026-07-28 removed sessions, so each request stands alone. A throwaway test of the chosen way worked with
the official Python client, in both the new and the older protocol.

## How it fits together

```
AI app ── POST /mcp + key ──> view ──> key check ──> tool list ──> tool ──> forms and models
Owner  ── login ───────────> Settings page ──> on/off, keys
```

New package `bambu_run/ai/`:

| File | Job |
|---|---|
| `protocol.py` | The MCP view: reads a message, checks the key, sends the answer |
| `registry.py` | Finds the tools listed in settings and describes them |
| `query.py` | The allowed tables and fields, and the query built from them |
| `tools.py` | Bambu-Run's own tools |
| `views.py` | The Settings page |

`registry.py` and the tools know nothing about MCP. The chat calls the same functions directly.

## Tools

Every name starts with `bambu_`, so tools of several apps don't clash.

### Read

| Tool | Answers |
|---|---|
| `describe_data` | Which tables and fields exist |
| `query_data` | Rows or grouped totals from one table: filters, grouping, sorting, limit |
| `printer_status` | What each printer does now, its AMS, and its errors. Also while paused |
| `statistics` | Used, prints, hours, failures, weeks left. Built on `spotlight.py` |
| `filament_stock` | Sealed boxes and opened spools per product. Built on `stock.py` |

- Tables: printers, readings, print jobs, filament use, spools, types, colors, stock, stock changes, charts, nozzles.
- Hidden: serial numbers, IP addresses, RFID ids, user accounts, cloud ids and links, raw cloud and printer data, and
  everything in the AI tables below.
- Fields are allowed one by one. A test fails when a model has a field that is neither allowed nor hidden, so a new
  field can't leak or be forgotten.
- Filters, grouping, sorting and totals use the same allowed list as the output.
- The device table can hold things that are not printers. Only printers are ever returned.
- Times use `BAMBU_RUN_TIMEZONE`. Text filters ignore upper and lower case.
- At most 500 rows. A cut-off answer says so.

### Add

| Tool | Uses | Must also |
|---|---|---|
| `add_filament_type` | `FilamentTypeForm` | Refuse a type that exists, also when the sub-type is empty |
| `add_filament_color` | `FilamentColorForm` | Rename matching spools like the page does, and say how many |
| `add_filament` | `FilamentForm` | Accept no RFID or AMS fields, see below |
| `add_stock` | `StockAddForm` | Say if it created a new product |
| `add_chart` | `SpotlightChartForm` | Refuse options that don't fit and list the ones that do. The form replaces them silently |

- The printer adds spools it can recognise by itself. For those brands `add_filament` first refuses and explains why;
  the AI can go on by saying the spool has no RFID tag.
- The renaming of spools moves out of the color view into a function that the page and the tool share.
- Each add happens completely or not at all, and returns what was saved and the page to see it.

### Errors

An error tells the AI what to do next, such as `'spools' has no field 'colour'. Fields: type, color, ...`. An unexpected
error only says that something went wrong. Its details go to the server log, never to the caller.

## Tools of other apps

```python
# settings.py of the project
BAMBU_RUN_AI_TOOLS = ["bambu_run.ai.tools", "weather.ai_tools"]
```

```python
# weather/ai_tools.py: plain functions, nothing imported from Bambu-Run
PREFIX = "weather"

def outside_now() -> dict:
    """Temperature and humidity outside right now."""
    return {"temperature": 21.5, "humidity": 48}

READ = [outside_now]
ADD = []
```

- The default is only `bambu_run.ai.tools`. Installing an app never adds its tools.
- `BAMBU_RUN_AI_ABOUT` adds a text of the project to what the AI is told, in MCP and in the chat. Empty by default.
- The description comes from the docstring, the arguments from the type hints.
- Two tools with one name, or a module that can't be loaded, is an error at start-up (a Django system check).
- Bambu-Run never names, imports or looks for another app.

## Security

1. **Off by default.** While off, `/mcp` answers 404, also after an upgrade.
2. **A key on every request**, at home too. It goes in the `Authorization: Bearer` header, never in the address. The
   check comes before anything else. A missing or wrong key gets 401.
3. **Keys** are 32 random bytes with the prefix `br_`. The database holds only a SHA-256 hash and the last 4 characters.
   The full key is shown once.
4. **Two kinds of key**: "Read only" (default) and "Read and add". A read-only key doesn't see the add tools and can't
   call them.
5. **A key belongs to a user.** It stops working when it is revoked, or when that user is no longer an active superuser.
6. **Only superusers** can open Settings. A project can add its own rule by subclassing the view, like the other views.
7. **The browser login doesn't count** on `/mcp`. A request with an `Origin` that isn't this site gets 403.
8. **Limits**: 120 requests a minute per key, counted per web process, and 1 MB per request. A large flood
   has to be stopped by the proxy in front.
9. **HTTPS**: Settings shows a warning when the page is opened over plain `http`.
10. **Log**: each add is logged with the key's name, the tool and what it created. Keys are never logged.

What stays: on plain `http` somebody on the same network can read a key, and names from downloaded models can try to
mislead an AI. The limits of the key still hold in both cases.

## Data

| Model | Table | Fields |
|---|---|---|
| `AISettings` | `infrastructure_ai_settings` | `is_mcp_on` (one row) |
| `AccessKey` | `infrastructure_ai_access_key` | `user`, `name`, `key_hash`, `last_four`, `can_add`, `created_at`, `last_used_at`, `revoked_at` |

`last_used_at` is saved at most once a minute. With a read-only database these can't be saved: Settings says so and MCP
stays off.

## Settings page

Reached from a cog in the user menu at the top right and at the bottom of the sidebar.

```
Settings
  MCP              [ on ]
  Address          http://raspberrypi.local/mcp   [copy]
                   ! Not encrypted. Use HTTPS before opening this to the internet.

  Access keys                                          [+ New key]
  Claude laptop    Read only       br_...3f9a   used 2 h ago   [Revoke]
  Desk assistant   Read and add    br_...81c2   never used     [Revoke]
```

The page has three tabs: AI Tool (the services and their API keys), MCP server (as above) and Appearance. A new key is made
on the connect page of AI Tool, which has the steps for each agent, shows the key once inside a finished setup, and waits
for the first connection. The parts are templates of their own, so a project with its own menu can include them. A link is
hidden when the project has no route for it.

**Appearance** is saved in the browser. `_theme.html` in the head of Bambu-Run's own base sets the theme before the page
shows. Midnight Navy Coral is CoreUI's dark theme with other colors, so charts and pages that only know dark and light
work as they are. A project with its own base keeps its own themes: Settings hides the choice there.

## AI Tool

The chat, a page for superusers. Each sees only their own chats. It covers the whole screen, with a way back that says what
the printers do now. The menu folds to a strip of icons. In Settings the user can keep it inside the dashboard instead.

```
browser ── POST text ──> chat_views.py ──> chat.py ──> services.py ──> AI service
        <── lines of JSON as it comes in ──   └──> the same tools as MCP
```

| File | Job |
|---|---|
| `chat.py` | The conversation: asks, runs tools, asks again, at most 15 times. Also the export |
| `services.py` | Three ways to talk to a service: Claude, OpenAI's Responses (also Grok), Chat Completions (Gemini, Ollama) |
| `vault.py` | Encrypts API keys with a key made from `SECRET_KEY` |
| `chat_views.py`, `connect_views.py` | The pages |

- **Plain HTTP with `requests`**, not the makers' libraries: those need Python 3.10+ and there would be four of them.
- **Read tools run right away, add tools wait.** The page shows what would be added. Anything but **Add** cancels it.
- **Switching service in a chat works.** Each answer is saved as the service wrote it, with a mark of the service, model
  and tools. The same mark gets it back unchanged, which they need for their hidden reasoning. Others get plain text.
- **The services say which models they have.** The list is read when a key is saved, and again when it is a day old and the
  page opens. Models that can't chat are left out by their names. The server only accepts a model from the list.
- **One answer at a time per chat**, reserved in the database, so nothing is added twice.
- **Threads:** an answer keeps one busy while it comes in. `gunicorn.conf.py` gives each worker 8.

Security:

1. A key is tried before it is saved, never shown again, and never sent to another address than it was entered for.
   Redirects are not followed. It is refused when `SECRET_KEY` is the default or short.
2. The page builds an answer from a fixed set of elements and never reads HTML. Images are left out, because their address
   could carry data away. Links go only to web addresses and pages of this site.
3. Names from downloaded models can still try to mislead the AI. It can only read, and add what the owner agrees to.

| Model | Table | Fields |
|---|---|---|
| `AIService` | `infrastructure_ai_service` | `kind`, `model`, `url`, `encrypted_key`, `last_four`, `known_models`, `updated_at` |
| `Chat` | `infrastructure_ai_chat` | `user`, `title`, `service`, `model`, `busy_since`, `created_at`, `updated_at` |
| `ChatMessage` | `infrastructure_ai_chat_message` | `chat`, `role`, `text`, `calls`, `results`, `raw`, `made_by`, `created_at` |

## Removing the old MCP server

The released version starts a second server on port 8808 that has no working key check, so upgrading must stop it.

- Remove `mcp_tools.py`, `bambu_mcp_server`, its service file, the Docker program, port 8808, the `mcp` extra and the
  `BAMBU_RUN_MCP_*` settings.
- `setup.sh` and `bambu-run.sh update` stop and remove an installed `bambu-run-mcp.service`.
- `setup.sh` no longer asks about MCP. It mentions the Settings page at the end.
- The README tells people who used the old server how to connect again.

## Checks before release

- Unit tests on Python 3.9 and 3.12: each tool, each security rule above, hidden fields through every argument.
- `statistics` equals the Spotlight page on the same data.
- On 3.12 the official MCP client connects with the new and the older protocol, with the library as a test dependency only.
- The official conformance checks for tools, headers and version handling.
- The chat with a real key of each service. The tests use pretend services that follow the documentation.
- `setup.sh` on a Raspberry Pi, new and as an upgrade; then a Docker build.
- Speed of the largest grouped query on the Pi. On a Mac it took 0.6 s for 86,400 readings.

## Left to the builder

Exact wording, styling within the current look, the order of fields, and how functions are split inside the package.
