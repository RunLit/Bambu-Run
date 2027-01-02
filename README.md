# Bambu-Run

<p align="center">
  <img src="docs/BambuRun.png" alt="Bambu-Run Logo" width="300"/>
</p>

Richer data, powerful customization for your Bambu Lab 3D printer.

Bambu-Run is a self-hosted web dashboard that gives you:
- Real-time monitoring and logging (temperatures, fan speeds, print progress, and more)
- Automatic filament inventory tracking and usage monitoring (AMS required)
- Stock of your unopened boxes, counted down when a new Bambu Lab spool is loaded
- Charts you can make yourself, from your own prints
- Answers from the AI you like: chat with it in the dashboard, or connect Claude, Cursor and other apps

All running on hardware you own.

### What You'll Need

Any always-on device works — a **Raspberry Pi** (3B+, 4, or 5) is ideal: beginner-friendly, runs Raspberry Pi OS out of the box, and quiet enough to tuck behind a desk. An old PC or laptop with Linux works too.

It runs quietly in the background 24/7, capturing every print, filament change, and AMS update the moment it happens. And the power bill? A Raspberry Pi 4 under light load draws about **5W**. That's roughly **43.8 kWh per year**, or the cost of **three cups of coffee**. ☕☕☕ Tuck it out of sight and forget it's there.

---

## What It Looks Like

<table>
  <tr>
    <td width="50%" valign="top">
      <p align="center"><strong>Live Dashboard</strong><br/>Real-time nozzle temps, bed temp, print progress, and chamber light.</p>
      <img src="https://github.com/user-attachments/assets/169ec3e5-62a9-4e96-afed-dc6ac2647aef" alt="Live Dashboard" width="100%"/>
    </td>
    <td width="50%" valign="top">
      <p align="center"><strong>AMS / Filament Slots</strong><br/>What's loaded right now, grouped by AMS unit, with humidity/temp.</p>
      <img src="https://github.com/user-attachments/assets/200ad65f-a716-4a52-98b2-d5f5ce2445b9" alt="AMS / Filament Slots" width="100%"/>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <p align="center"><strong>Filament Inventory</strong><br/>Every spool you own: color, type, remaining %, and where it is.</p>
      <img src="docs/images/filament-inventory.png" alt="Filament Inventory" width="100%"/>
    </td>
    <td width="50%" valign="top">
      <p align="center"><strong>Stock</strong><br/>Sealed boxes and opened spools, per product.</p>
      <img src="docs/images/filament-stock.png" alt="Stock" width="100%"/>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <p align="center"><strong>Historical Charts</strong><br/>Filament remaining and nozzle temp over time, per printer.</p>
      <img src="https://github.com/user-attachments/assets/11913c62-254f-4ba6-8d93-d5c27a9406be" alt="Historical Charts" width="100%"/>
    </td>
    <td width="50%" valign="top">
      <p align="center"><strong>Hotend Wear Tracking</strong><br/>Used time and wear per hotend slot, handy for multi-nozzle setups.</p>
      <img src="https://github.com/user-attachments/assets/defee0da-772c-40c2-8dcf-9d3f230cc5ee" alt="Hotend Wear Tracking" width="100%"/>
    </td>
  </tr>
  <tr>
    <td colspan="2">
      <p align="center"><strong>Spotlight</strong><br/>What did you print this year, and what should you buy next? <a href="#spotlight">Make your own charts</a> from your prints.</p>
      <img src="docs/images/spotlight.gif" alt="Scrolling through the Spotlight page while its charts draw themselves" width="100%"/>
    </td>
  </tr>
  <tr>
    <td colspan="2">
      <p align="center"><strong>AI Tool</strong><br/>Ask about your prints in plain words, and the AI looks it up in your own data. <a href="#ai-tool">Chat in the dashboard</a>, or <a href="#connecting-your-ai-agent-mcp">connect your own AI agent</a> over MCP.</p>
      <img src="docs/images/ai-tool.gif" alt="Asking AI Tool which material was used most this year, and getting the answer from the print history" width="100%"/>
    </td>
  </tr>
</table>

---

## Version History

| Version | Date | What's new |
|---|---|---|
| [**0.3.1**](https://github.com/RunLit/Bambu-Run/releases/tag/v0.3.1) | Jan 2027 | The AI can look at a print minute by minute, for about half the cost |
| [0.3.0](https://github.com/RunLit/Bambu-Run/releases/tag/v0.3.0) | Jan 2027 | **AI Tool** to chat about your prints, **MCP** built in to connect your own AI agent, Settings page with three themes |
| [0.2.0](https://github.com/RunLit/Bambu-Run/releases/tag/v0.2.0) | Dec 2026 | **Stock** for your unopened boxes, **Spotlight** charts you can make yourself, sortable spool list, **Deplete** button, current Bambu Lab colors |
| 0.1.10 to 0.1.15 | Jul to Dec 2026 | Faster dashboard, X2D fixes |
| 0.1.8 | Jun 2026 | Several printers in one dashboard |
| 0.1.4 | Mar 2026 | MCP server for AI agents, print history from Bambu Cloud |
| 0.1.1 | Mar 2026 | Native setup for Raspberry Pi, without Docker |

Updating from an older version? Follow the [0.3.0 update guide](https://github.com/RunLit/Bambu-Run/releases/tag/v0.3.0). All versions are on the [releases page](https://github.com/RunLit/Bambu-Run/releases).

---

## Table of Contents

- [What It Looks Like](#what-it-looks-like)
- [Version History](#version-history)
- [Native Setup (Recommended for Raspberry Pi)](#native-setup-recommended-for-raspberry-pi)
  - [What You'll Need](#what-youll-need)
  - [Clone and run setup.sh](#clone-and-run-setupsh)
  - [Managing Bambu-Run](#managing-bambu-run)
  - [Updating](#updating)
  - [Troubleshooting (Native)](#troubleshooting-native)
- [Docker Setup](#docker-setup)
- [Tracking Unopened Spools](#tracking-unopened-spools)
- [Spotlight](#spotlight)
- [AI Tool](#ai-tool)
- [Connecting Your AI Agent (MCP)](#connecting-your-ai-agent-mcp)
- [Appearance](#appearance)
- [Batch Importing Filament Colors and Filament Types](#batch-importing-filament-colors-and-filament-types)

---

## Native Setup (Recommended for Raspberry Pi)

No Docker required. Works on any Raspberry Pi (including 32-bit Pi Model B) running Raspberry Pi OS with Python 3.10+.

### What You'll Need

- Raspberry Pi on your local network (Python 3.10+)
- Bambu Lab printer
- Bambu Lab account **email and password**

### Clone and run setup.sh

```bash
git clone https://github.com/RunLit/Bambu-Run.git
cd Bambu-Run
bash setup.sh
```

That's it! The script handles everything interactively, just answer the prompts. When it finishes, open `http://<ip>` from any device on same network.

The script is safe to re-run at any time.

---

**What the script does**:

- **Dependencies**: creates a Python virtual environment, installs all packages
- **Credentials**: prompts for your **BambuLab Cloud account** email, password, and timezone; auto-generates a `DJANGO_SECRET_KEY`; writes `.env`
- **Bambu Cloud auth**: runs `bambu_collector --once`; 
  - Bambu Lab will send a 6-digit code to your email; check you email box and enter it when prompted; 
  - the resulting token is saved to `.env` automatically; future restarts skip this step
- **Dashboard login**: runs `createsuperuser`; choose a username and password for Bambu-Run web UI log in
- **Services**: installs and starts two systemd services (`bambu-run-web` and `bambu-run-collector`), enables linger so they auto-start on boot
- **Port 80**: sets an `iptables` redirect (80 to 8000) so you can reach the dashboard at a plain `http://<pi-ip>` with no port number; persisted via `iptables-persistent` across reboots. 

---

### Managing Bambu-Run

All commands manage Bambu-Run encapsulated in `./native/bambu-run.sh`. Alternatively, you can do it yourself with systemctl commands.
```bash
./native/bambu-run.sh status    # service status
./native/bambu-run.sh logs      # tail live logs (Ctrl+C to stop)
./native/bambu-run.sh restart   # restart both services
./native/bambu-run.sh stop      # stop everything
./native/bambu-run.sh update    # git pull + pip install + migrate + restart
```

### Updating

Your spools, prints and settings are kept. Back up the database first, then update:

```bash
cd ~/Bambu-Run
./native/bambu-run.sh stop
cp data/db.sqlite3 ~/bambu-run-backup.sqlite3
./native/bambu-run.sh start
./native/bambu-run.sh update
```

Coming from 0.1.x? The [0.2.0 release notes](https://github.com/RunLit/Bambu-Run/releases/tag/v0.2.0) have a few extra steps to do once.

### Troubleshooting (Native)

**Services die when SSH disconnects:** `sudo loginctl enable-linger $USER`

**Services not starting:** `./native/bambu-run.sh status` and `./native/bambu-run.sh logs`

**Auth errors / token expired:** Remove `BAMBU_TOKEN` from `.env` and re-run `bash setup.sh`

**Uninstall:**
```bash
systemctl --user disable --now bambu-run-web bambu-run-collector
rm ~/.config/systemd/user/bambu-run-{web,collector}.service
systemctl --user daemon-reload
```

**Wipe everything and start over:**
```bash
# Stop and remove services
systemctl --user stop bambu-run-web bambu-run-collector
systemctl --user disable bambu-run-web bambu-run-collector
rm ~/.config/systemd/user/bambu-run-{web,collector}.service
systemctl --user daemon-reload

# Remove port redirect (replace 80 with whatever port you chose during setup)
sudo iptables -t nat -D PREROUTING -p tcp --dport 80 -j REDIRECT --to-port 8000 2>/dev/null || true
sudo iptables -t nat -D OUTPUT -o lo -p tcp --dport 80 -j REDIRECT --to-port 8000 2>/dev/null || true
sudo netfilter-persistent save 2>/dev/null || true

# Delete repo — wipes venv, database, and .env
cd ~
rm -rf ~/Bambu-Run

# Re-clone and run setup from scratch
git clone https://github.com/RunLit/Bambu-Run.git
cd Bambu-Run
bash setup.sh
```

### Pointing at an External Postgres Database (Read-Only)

If you already have printer data in a Postgres database (e.g. shared with
another Django project using the same `infrastructure_*` tables) and want this
install to act as a read-only viewer instead of collecting its own data:

```bash
cd ~/Bambu-Run

# 1. Stop and disable the collector — it's the only thing that writes to the
#    database (PrinterMetrics, FilamentSnapshot, PrintJob). A read-only DB
#    user will make it crash-loop, so turn it off.
systemctl --user stop bambu-run-collector.service
systemctl --user disable bambu-run-collector.service

# 2. Install the Postgres driver
.venv/bin/pip install ".[postgres]"

# 3. Edit .env — point at Postgres with a read-only user, and switch sessions
#    to signed cookies so login doesn't need to write to django_session
cat >> .env <<'EOF'
DB_ENGINE=postgresql
DB_NAME=your_db_name
DB_USER=your_readonly_user
DB_PASSWORD=your_readonly_password
DB_HOST=your_db_host
DB_PORT=5432
SESSION_ENGINE=signed_cookies
EOF

# 4. Restart the web service (do NOT run `manage.py migrate` — the schema
#    already exists in that database, and a read-only user can't apply
#    migrations anyway)
systemctl --user restart bambu-run-web.service
```

You'll need a login that already exists in that database's `auth_user`
table — this install can't create one itself without write access. AI Tool and MCP
don't work this way, because they save chats and keys.

---

## Docker Setup

Requires Docker and Docker Compose installed. Assumes you already know how to get there.

**Clone and configure:**

```bash
git clone https://github.com/RunLit/Bambu-Run.git
cd Bambu-Run
cp .env.example .env
# Edit .env: set BAMBU_USERNAME, BAMBU_PASSWORD, TIMEZONE
```

**First-time auth** (Bambu Lab sends a 6-digit verification code to your email):

```bash
docker compose build
docker compose run --rm bambu-run python standalone/manage.py migrate --noinput
docker compose run --rm bambu-run python standalone/manage.py bambu_collector --once
# Paste the printed token into .env as BAMBU_TOKEN=...
```

**Start and create your dashboard login:**

```bash
docker compose up -d
docker compose exec bambu-run python standalone/manage.py createsuperuser
```

Dashboard is at `http://<host-ip>:8000`.

**Common operations:**

```bash
docker compose logs -f                          # live logs
docker compose down                             # stop (data preserved in volume)
git pull && docker compose up -d --build        # update
```

**Troubleshooting:** Auth errors → remove `BAMBU_TOKEN` from `.env` and re-run the auth step. No data → check `docker compose logs -f` for MQTT connection errors.

---

## Tracking Unopened Spools

**Filament Inventory → Stock** lists every product you own, with its sealed boxes and opened spools. Click a product to see its spools, and use **−** and **+** to change the sealed boxes. Nothing is saved until you press **Apply** and confirm the list of changes.

Use **Add Stock** to enter several boxes at once, or a product you have never opened. If a product isn't in the list, you can create it in the same window.

- **Bambu Lab spools:** the first time the AMS reads a new spool's RFID, one box comes off the count.
- **Spools without RFID:** press **I opened one** when you open a box.
- Every change is listed under **Recent changes** and can be undone.

## Spotlight

**Filament Inventory → Spotlight** turns your prints and spools into a few big charts: what to buy next, filament used per month, your colors, when you print, and how often a print fails. Edit, move or remove any of them.

Press **Add Chart** to make your own. Pick what to **show** and **by** what, then the chart type and the period. **Split by** puts several series in one chart (for example one color per type), and **Also show** adds a second chart that shares the same months. The preview changes as you pick.

- **What to buy next** divides what is left of each filament by what you use per week, so you don't have to set a minimum yourself.
- Grams come from Bambu Cloud. The collector saves them after each print; for older prints, run `.venv/bin/python standalone/manage.py bambu_sync_cloud --limit 100` once.
- Printers in LAN-only mode have no grams, so only the charts about prints, hours and failures work there.

## AI Tool

Ask about your printers and filament in plain words: *What will I run out of first? When do my prints fail most?* The AI looks it up in your own data. It can also add filament types, colors, spools, stock and Spotlight charts. It shows you what it wants to add, and nothing is saved until you press **Add**.

1. Open **Settings** (the cog at the bottom of the sidebar, or in the menu at the top right).
2. Under **AI Tool**, pick Claude, ChatGPT, Gemini, Grok, or a program on your own computer such as Ollama. Paste your API key and save.
3. Open **AI Tool** in the sidebar.

- You pay the AI service for what you use. A plan like Claude Pro or ChatGPT Plus usually doesn't include an API key.
- Pick a model under the message box. The list comes from the service itself and updates daily, so new models show up by themselves.
- Your questions, and the data needed to answer them, go to the service you pick. With a program on your own computer they stay at home.
- Chats are saved. Rename, delete or export them from the menu above the chat. An export as text can be given to another AI, to go on there.
- The API key is saved encrypted with `DJANGO_SECRET_KEY`. If you change that, enter the API key again.

## Connecting Your AI Agent (MCP)

Claude Code, Claude Desktop, Codex, Cursor, Gemini CLI and other agents that support MCP can use the same data and tools. This is off until you turn it on.

Open **AI Tool → Connect your AI agent**, pick your agent and follow the steps. You get a finished setup to copy, with the key filled in. For Claude Code it looks like this:

```bash
claude mcp add --transport http bambu-run http://<ip>/mcp --header "Authorization: Bearer br_..."
```

- **Read only** is enough for questions. The other choice also lets the agent add filament, stock and charts.
- Keys work only for `/mcp`, and you can revoke them at any time in **Settings → MCP server**. Agents never see serial numbers, IP addresses or passwords.
- To use it away from home, put Bambu-Run behind HTTPS first (a VPN, a tunnel or a reverse proxy). Over plain `http`, others on the network can read the key.
- Apps that only accept a sign-in page instead of a key, such as ChatGPT, can't connect yet.

**Used the MCP server on port 8808 before?** It is gone, and this replaces it. After updating, run `./native/bambu-run.sh update` a second time so the old service is removed, then connect your agents again as above.

### Adding tools of your own

Bambu-Run is a Django app, so you can run it in a project with other apps, and give the AI their tools too. Write plain functions:

```python
# weather/ai_tools.py
PREFIX = "weather"

def outside_now() -> dict:
    """Temperature and humidity outside right now."""
    return {"temperature": 21.5, "humidity": 48}

READ = [outside_now]
ADD = []  # functions that save something: these need a "Read and add" key, or your OK in the chat
```

and list them in the settings of your project:

```python
BAMBU_RUN_AI_TOOLS = ["bambu_run.ai.tools", "weather.ai_tools"]
BAMBU_RUN_AI_ABOUT = "The weather_ tools know the weather at home."
```

`BAMBU_RUN_AI_ABOUT` is optional. Without it the AI is only told about printers, so it may overlook your tools.

The AI reads the docstring and the type hints. The chat and MCP both get the tools, for everybody who can use them. In your own project, also install `bambu-run[chat]` for the chat, and give gunicorn threads (`--threads 8`), because each answer keeps one busy while it comes in.

## Marking a Spool as Depleted

The printer can still report some filament on a spool that is empty. Press **Deplete** next to the spool in **Filament Inventory** to mark it yourself. The spool stays in the list, but no longer counts as low or opened, and new prints don't clear the mark. Press **Undo** to take it back, with the amount the printer reported.

## Appearance

**Settings → Appearance** has three themes: Bambu-Run Dark, Bambu-Run Light and RunLit Midnight Navy Coral. It also sets whether AI Tool fills the whole screen or stays inside the dashboard. Both are saved in the browser, so every device can have its own.

## Batch Importing Filament Colors and Filament Types

Bambu-Run ships with a full Bambu Lab color catalog under `docs/Bambu_Color_Catalog/` (one `.txt` file per filament sub-type, e.g. `PLA Basic.txt`, `PETG HF.txt`). Importing these populates the **Filament Colors** database so the dashboard shows proper color names instead of raw hex codes. Spools that already show a hex code get their name too, and `./native/bambu-run.sh update` imports new colors for you. Some colors are listed twice, because the RFID tag carries another code than Bambu Lab's own list.

### Adding your own colors

Need a filament type that isn't in the bundled catalog? Create your own `.txt` file and point the importer at it.

**File naming** — the filename determines the filament type and sub-type:
```
PLA Basic.txt     → type: PLA,  sub-type: PLA Basic
PETG HF.txt       → type: PETG, sub-type: PETG HF
ABS.txt           → type: ABS,  sub-type: ABS
```

**File format** — list each color on its own line, either as two rows (name then hex) or on the same line:
```
Jade White
Hex:#FFFFFF

Black Walnut    #4F3F24
```

Bambu Lab's website filament pages and their downloadable PDF catalogs are a reliable source — both list color names alongside hex codes you can copy directly.

### When to run this

Run the import **once after first setup** to seed the full color catalog in one go, rather than adding colors one by one. Run it again any time you want to add colors for a new filament type. Re-running is always safe — duplicates are detected and skipped automatically.

### Import all colors (recommended)

If the container is already running (`docker compose up -d`):

```bash
docker compose exec bambu-run python standalone/manage.py bambu_import_colors docs/Bambu_Color_Catalog/
```

If the container is not running yet:

```bash
docker compose run --rm bambu-run python standalone/manage.py bambu_import_colors docs/Bambu_Color_Catalog/
```

### Import a file from your computer

If your `.txt` color file lives on your Mac, Pi, or any machine running Docker (i.e. not inside the repo), copy it into the container first, then run the importer:

```bash
# Step 1 — copy the file from your machine into the container
docker compose cp /path/to/your/PLA\ Basic.txt bambu-run:/tmp/

# Step 2 — run the importer against the copied path
docker compose exec bambu-run python standalone/manage.py bambu_import_colors /tmp/PLA\ Basic.txt
```

To import a whole folder of files at once:

```bash
# Step 1 — copy the folder
docker compose cp /path/to/your/color_catalog/ bambu-run:/tmp/color_catalog/

# Step 2 — import everything in it
docker compose exec bambu-run python standalone/manage.py bambu_import_colors /tmp/color_catalog/
```

> **macOS tip:** You can drag a file from Finder into the terminal to paste its full path.

### Import a single filament type

To import only one sub-type from the bundled catalog (e.g. just PLA Basic):

```bash
docker compose exec bambu-run python standalone/manage.py bambu_import_colors "docs/Bambu_Color_Catalog/PLA Basic.txt"
```

### Preview before importing (dry run)

Check what would be added without writing anything to the database:

```bash
docker compose exec bambu-run python standalone/manage.py bambu_import_colors docs/Bambu_Color_Catalog/ --dry-run
```

### What the output means

```
Processing: PLA Basic.txt  →  type='PLA'  sub_type='PLA Basic'
  Parsed 40 color(s).
  + 'Bambu Green' #009F87  (PLA / PLA Basic)
  + 'Jade White'  #FFFFFF  (PLA / PLA Basic)
  ...
──────────────────────────────────────────────────
  Created:              40
  Skipped (duplicate):  0
```

- **Created** — new color entries added to the database
- **Skipped (duplicate)** — already existed, not changed
- **Skipped (no type)** — only shown if `--no-auto-create-filament-type` is used and the filament type isn't in the database yet
