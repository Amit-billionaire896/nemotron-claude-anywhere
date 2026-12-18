# Nemotron Claude Anywhere

A hardened, fast git repository with dual-model speed routing for Claude Code via NVIDIA NIM.

## Architecture

- **Main Model**: `nvidia/nemotron-3-ultra-550b-a55b` (for primary coding tasks)
- **Fast Model**: `nvidia/nemotron-3-nano-30b-a3b` (for background sub-tasks, routed via `haiku`/`nano` model names)
- **Proxy**: FastAPI server on `127.0.0.1:4000` translating Anthropic `/v1/messages` to NVIDIA NIM

## Repository Structure

```
nemotron-claude-anywhere/
├── requirements.txt      # Python dependencies (fastapi, uvicorn, httpx)
├── install.sh           # Universal installer (Termux + Linux/Cloud Shell)
├── proxy.py             # FastAPI proxy with dual-model routing
├── .gitignore           # Standard ignores
├── memory_system.py     # Advanced memory system with web UI
├── cloud_sync.py        # Cloud automation with Google Drive sync
└── README.md            # This file
```

## Quick Start

### Google Cloud Shell / Linux

```bash
# Clone and install
git clone https://github.com/nvidiaxyz99/nemotron-claude-anywhere.git
cd nemotron-claude-anywhere
chmod +x install.sh
./install.sh
```

The installer will:
1. Fix broken `rust-coreutils` if present
2. Install system packages (python3-venv, curl, git, nodejs, npm)
3. Create Python virtual environment `~/ai-proxy-env`
4. Install Python requirements
5. Install `@anthropic-ai/claude-code` globally via npm
6. Copy `proxy.py` to `~/proxy.py`
7. Create `~/.claude/settings.json` with bypass permissions
8. Create `~/.claude.json` with onboarding complete
9. Prompt for `NVIDIA_API_KEY` and save to `~/.env` (chmod 600)
10. Create `~/bin/start-ai` launcher script

### After Installation

```bash
# Start the system
start-ai
```

This will:
1. Load environment from `~/.env`
2. Set Anthropic proxy environment variables
3. Start uvicorn proxy server on `127.0.0.1:4000`
4. Poll `/health` endpoint until ready
5. Launch `claude --dangerously-skip-permissions` in `~/my-project`

### Android Termux

```bash
# In Termux
git clone https://github.com/nvidiaxyz99/nemotron-claude-anywhere.git
cd nemotron-claude-anywhere
chmod +x install.sh
./install.sh
```

The Termux installer will:
1. Install `proot-distro`, `rclone`, `git`
2. Create `to-gdrive` and `from-gdrive` scripts for proot-distro backup/restore
3. Install Ubuntu in proot-distro
4. Run the Linux installer inside Ubuntu via `proot-distro login`

## Memory System

Advanced memory persistence across sessions with local web UI (like Obsidian):

```bash
# Launch memory dashboard
memory-dashboard
```

Then open `http://127.0.0.1:8765` in your browser to see:
- **Dashboard**: Stats, recent activity
- **Tasks**: Task management with priorities
- **Memory Entries**: All stored outputs, notes, errors
- **Alerts**: Warnings, errors, alerts with acknowledgment
- **Sessions**: Historical session tracking

### Memory Features

- **Persistent across sessions** - SQLite database survives restarts
- **Local web UI** - No terminal needed, access via browser
- **Google Drive sync** - Automatic backup via rclone
- **Alert system** - Info, warning, error, alert, success levels
- **Task tracking** - Pending, in_progress, completed, failed with priorities
- **Tagging** - Automatic and manual tagging for organization

## Cloud Automation

Run the complete automation pipeline:

```bash
cd nemotron-claude-anywhere
python3 cloud_sync.py
```

This executes:

### Pre-Repo Tasks
- ✅ Check prerequisites (rclone, gcloud, gh, git, python3, node, NVIDIA_API_KEY, GDrive access)
- ✅ Setup Google Drive authentication for rclone
- ✅ Setup internal device requirements (PATH, start-ai, memory-dashboard)

### Repo Tasks
- ✅ Verify repository exists
- ✅ Verify 4 required files (requirements.txt, install.sh, proxy.py, .gitignore)
- ✅ Test proxy.py syntax
- ✅ Live test proxy server (health + both models return 200 OK)
- ✅ Push to GitHub as public repository

### Post-Repo Tasks
- ✅ Sync repository to Google Drive (timestamped archive)
- ✅ Sync memory system to Google Drive
- ✅ Verify cloud sync

## Dual-Model Routing

The proxy automatically routes requests based on model name:

| Requested Model | Routes To |
|----------------|-----------|
| `claude-sonnet-5-5`, `claude-opus-5-5`, `claude-fable-5-2` | `nvidia/nemotron-3-ultra-550b-a55b` |
| `claude-haiku-4-5`, `claude-haiku-3-5`, `nano` | `nvidia/nemotron-3-nano-30b-a3b` |

## API Endpoints

- `GET /health` - Health check with model info
- `POST /v1/messages` - Anthropic-compatible messages endpoint (streaming + non-streaming)

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `NVIDIA_API_KEY` | NVIDIA NIM API key | Required |
| `ANTHROPIC_BASE_URL` | Proxy URL | `http://127.0.0.1:4000` |
| `ANTHROPIC_AUTH_TOKEN` | Dummy token | `sk-dummy` |
| `ANTHROPIC_MODEL` | Main model name | `claude-sonnet-5-5` |
| `ANTHROPIC_SMALL_FAST_MODEL` | Fast model name | `claude-haiku-4-5` |

## Google Drive Setup

The system uses rclone with gcloud authentication:

```bash
# Manual setup if needed
gcloud auth login
gcloud auth application-default login
# Then run cloud_sync.py which configures rclone automatically
```

## File Locations

| Component | Location |
|-----------|----------|
| Proxy server | `~/proxy.py` |
| Virtual env | `~/ai-proxy-env/` |
| Claude settings | `~/.claude/settings.json` |
| Claude config | `~/.claude.json` |
| Environment | `~/.env` (chmod 600) |
| Launcher | `~/bin/start-ai` |
| Memory DB | `~/my-project/memory/memory.db` |
| Memory Web UI | `http://127.0.0.1:8765` |
| Cloud storage | `~/cloud-storage/` |
| Logs | `~/my-project/logs/` |

## Troubleshooting

### Proxy won't start
```bash
# Check logs
cat ~/proxy.log

# Test manually
cd ~ && source ai-proxy-env/bin/activate && python3 proxy.py
```

### GitHub push fails
```bash
# Check auth
gh auth status

# Re-authenticate
gh auth login
```

### Google Drive sync fails
```bash
# Test rclone
rclone lsd gdrive:

# Re-run auth setup
python3 -c "
from cloud_sync import CloudSyncAutomation
a = CloudSyncAutomation()
a.setup_gdrive_auth()
"
```

### Memory dashboard not accessible
```bash
# Check if running
curl http://127.0.0.1:8765

# Restart
memory-dashboard
```

## License

MIT License - Feel free to use and modify.