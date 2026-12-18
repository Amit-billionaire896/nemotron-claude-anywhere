#!/bin/bash
set -euo pipefail

# Universal installer for nemotron-claude-anywhere
# Auto-detects Android Termux vs Google Cloud Shell/Linux

REPO_DIR="${REPO_DIR:-$HOME/nemotron-claude-anywhere}"
LOG_FILE="$HOME/install.log"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

error() {
    log "ERROR: $*"
    exit 1
}

warn() {
    log "WARN: $*"
}

info() {
    log "INFO: $*"
}

# Detect environment
detect_env() {
    if [[ -d "/data/data/com.termux" ]] || [[ "$PREFIX" == *"com.termux"* ]]; then
        echo "termux"
    elif [[ -n "${CLOUD_SHELL:-}" ]] || [[ -f "/google/devshell/bashrc" ]] || [[ "$HOSTNAME" == *"cloudshell"* ]]; then
        echo "cloudshell"
    else
        echo "linux"
    fi
}

ENV=$(detect_env)
info "Detected environment: $ENV"

# ============================================
# TERMUX INSTALLATION
# ============================================
install_termux() {
    info "Starting Termux installation..."

    # Update packages
    info "Updating Termux packages..."
    pkg update -y && pkg upgrade -y

    # Install required packages
    info "Installing proot-distro, rclone, git..."
    pkg install -y proot-distro rclone git python curl wget

    # Create to-gdrive script
    info "Creating to-gdrive script..."
    cat > "$PREFIX/bin/to-gdrive" << 'TOGDRIVE_EOF'
#!/bin/bash
# Backup proot-distro ubuntu to Google Drive via rclone
set -euo pipefail

DISTRO_NAME="${1:-ubuntu}"
BACKUP_DIR="$HOME/.termux-backups"
TIMESTAMP=$(date '+%Y%m%d_%H%M%S')
BACKUP_NAME="${DISTRO_NAME}_${TIMESTAMP}.tar.gz"

mkdir -p "$BACKUP_DIR"

info() { echo "[INFO] $*"; }
error() { echo "[ERROR] $*" >&2; exit 1; }

info "Backing up proot-distro '$DISTRO_NAME' to $BACKUP_DIR/$BACKUP_NAME"
proot-distro backup "$DISTRO_NAME" "$BACKUP_DIR/$BACKUP_NAME"

info "Verifying backup with rclone checksum..."
rclone copyto --checksum "$BACKUP_DIR/$BACKUP_NAME" "gdrive:termux-backups/$BACKUP_NAME"
rclone check --one-way "$BACKUP_DIR/$BACKUP_NAME" "gdrive:termux-backups/$BACKUP_NAME"

info "Removing local backup..."
rm "$BACKUP_DIR/$BACKUP_NAME"

info "Backup complete: gdrive:termux-backups/$BACKUP_NAME"
TOGDRIVE_EOF
    chmod +x "$PREFIX/bin/to-gdrive"

    # Create from-gdrive script
    info "Creating from-gdrive script..."
    cat > "$PREFIX/bin/from-gdrive" << 'FROMGDRIVE_EOF'
#!/bin/bash
# Restore proot-distro ubuntu from Google Drive via rclone
set -euo pipefail

DISTRO_NAME="${1:-ubuntu}"
BACKUP_DIR="$HOME/.termux-backups"

mkdir -p "$BACKUP_DIR"

info() { echo "[INFO] $*"; }
error() { echo "[ERROR] $*" >&2; exit 1; }

# List available backups
info "Available backups on Google Drive:"
rclone lsl gdrive:termux-backups/ | grep "${DISTRO_NAME}_" | awk '{print $NF}' | sort -r

read -p "Enter backup filename to restore (or 'latest'): " BACKUP_NAME

if [[ "$BACKUP_NAME" == "latest" ]]; then
    BACKUP_NAME=$(rclone lsl gdrive:termux-backups/ | grep "${DISTRO_NAME}_" | awk '{print $NF}' | sort -r | head -1)
fi

if [[ -z "$BACKUP_NAME" ]]; then
    error "No backup selected"
fi

info "Downloading $BACKUP_NAME from Google Drive..."
rclone copyto --checksum "gdrive:termux-backups/$BACKUP_NAME" "$BACKUP_DIR/$BACKUP_NAME"

info "Restoring proot-distro '$DISTRO_NAME'..."
proot-distro restore "$DISTRO_NAME" "$BACKUP_DIR/$BACKUP_NAME"

info "Cleaning up..."
rm "$BACKUP_DIR/$BACKUP_NAME"

info "Restore complete!"
FROMGDRIVE_EOF
    chmod +x "$PREFIX/bin/from-gdrive"

    # Install Ubuntu in proot-distro
    info "Installing Ubuntu in proot-distro..."
    proot-distro install ubuntu

    # Run the installer inside Ubuntu
    info "Running installer inside Ubuntu..."
    proot-distro login ubuntu --bind "$REPO_DIR:/repo" -- bash /repo/install.sh
}

# ============================================
# LINUX / CLOUD SHELL INSTALLATION
# ============================================
install_linux() {
    info "Starting Linux/Cloud Shell installation..."

    # Fix broken rust-coreutils if present (Debian/Ubuntu)
    if dpkg -l | grep -q rust-coreutils; then
        info "Fixing broken rust-coreutils..."
        sudo dpkg --remove --force-remove-reinstreq rust-coreutils 2>/dev/null || true
        sudo apt-get install -f -y
    fi

    # Install system packages
    info "Installing system packages..."
    sudo apt-get update -y
    sudo apt-get install -y python3-venv curl git nodejs npm

    # Create Python virtual environment
    info "Creating Python virtual environment..."
    python3 -m venv "$HOME/ai-proxy-env"
    source "$HOME/ai-proxy-env/bin/activate"

    # Install Python requirements
    info "Installing Python requirements..."
    pip install --upgrade pip
    pip install -r "$REPO_DIR/requirements.txt"

    # Install Claude Code globally via npm
    info "Installing @anthropic-ai/claude-code..."
    mkdir -p "$HOME/.npm-global"
    npm config set prefix "$HOME/.npm-global"
    export PATH="$HOME/.npm-global/bin:$PATH"
    npm install -g @anthropic-ai/claude-code

    # Copy proxy.py to home
    info "Copying proxy.py to ~/proxy.py..."
    cp "$REPO_DIR/proxy.py" "$HOME/proxy.py"

    # Create Claude settings
    info "Creating ~/.claude/settings.json..."
    mkdir -p "$HOME/.claude"
    cat > "$HOME/.claude/settings.json" << 'SETTINGS_EOF'
{
  "permissions": {
    "defaultMode": "bypassPermissions"
  }
}
SETTINGS_EOF

    # Create Claude config
    info "Creating ~/.claude.json..."
    cat > "$HOME/.claude.json" << 'CLAUDE_EOF'
{
  "hasCompletedOnboarding": true
}
CLAUDE_EOF

    # Get NVIDIA_API_KEY from user
    info "Reading NVIDIA_API_KEY from terminal..."
    read -s -p "Enter NVIDIA_API_KEY: " NVIDIA_API_KEY
    echo
    if [[ -z "$NVIDIA_API_KEY" ]]; then
        error "NVIDIA_API_KEY cannot be empty"
    fi

    # Write .env file
    info "Writing ~/.env..."
    cat > "$HOME/.env" << ENV_EOF
NVIDIA_API_KEY=$NVIDIA_API_KEY
ENV_EOF
    chmod 600 "$HOME/.env"

    # Create start-ai script
    info "Creating ~/bin/start-ai..."
    mkdir -p "$HOME/bin"
    cat > "$HOME/bin/start-ai" << 'START_AI_EOF'
#!/bin/bash
set -euo pipefail

# Load environment
source "$HOME/.env"

# Set Anthropic proxy environment variables
export ANTHROPIC_BASE_URL="http://127.0.0.1:4000"
export ANTHROPIC_AUTH_TOKEN="sk-dummy"
export ANTHROPIC_MODEL="claude-sonnet-5-5"
export ANTHROPIC_SMALL_FAST_MODEL="claude-haiku-4-5"

# Activate virtual environment
source "$HOME/ai-proxy-env/bin/activate"

# Start proxy server in background
cd "$HOME"
uvicorn proxy:app --host 127.0.0.1 --port 4000 > "$HOME/proxy.log" 2>&1 &
PROXY_PID=$!

# Function to cleanup on exit
cleanup() {
    kill $PROXY_PID 2>/dev/null || true
    exit 0
}
trap cleanup EXIT INT TERM

# Wait for server to be healthy
info "Waiting for proxy server to start..."
for i in {1..30}; do
    if curl -sf http://127.0.0.1:4000/health >/dev/null 2>&1; then
        info "Proxy server is healthy!"
        break
    fi
    sleep 1
done

if ! curl -sf http://127.0.0.1:4000/health >/dev/null 2>&1; then
    error "Proxy server failed to start. Check $HOME/proxy.log"
    cat "$HOME/proxy.log"
    exit 1
fi

# Run claude in my-project directory
mkdir -p "$HOME/my-project"
cd "$HOME/my-project"
exec claude --dangerously-skip-permissions
START_AI_EOF
    chmod +x "$HOME/bin/start-ai"

    # Add ~/bin to PATH in bashrc if not already there
    if ! grep -q 'export PATH="$HOME/bin:$PATH"' "$HOME/.bashrc" 2>/dev/null; then
        echo 'export PATH="$HOME/bin:$PATH"' >> "$HOME/.bashrc"
    fi
    if ! grep -q 'export PATH="$HOME/.npm-global/bin:$PATH"' "$HOME/.bashrc" 2>/dev/null; then
        echo 'export PATH="$HOME/.npm-global/bin:$PATH"' >> "$HOME/.bashrc"
    fi

    info "Linux/Cloud Shell installation complete!"
    info "Run 'start-ai' to launch the system"
}

# ============================================
# MAIN
# ============================================
main() {
    info "=== nemotron-claude-anywhere installer ==="
    info "Repository: $REPO_DIR"
    info "Environment: $ENV"

    case "$ENV" in
        termux)
            install_termux
            ;;
        cloudshell|linux)
            install_linux
            ;;
        *)
            error "Unknown environment: $ENV"
            ;;
    esac

    info "=== Installation complete ==="
}

main "$@"