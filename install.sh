#!/usr/bin/env bash
# Universal installer for nemotron-claude-anywhere
# Auto-detects: Android Termux vs Google Cloud Shell/Linux

set -euo pipefail

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

log_info() { echo -e "${BLUE}[INFO]${NC} $*"; }
log_success() { echo -e "${GREEN}[SUCCESS]${NC} $*"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $*"; }

# Detect environment
detect_env() {
    if [[ -d "/data/data/com.termux" ]] || [[ "${TERMUX_VERSION:-}" != "" ]]; then
        echo "termux"
    elif [[ -f "/.dockerenv" ]] || grep -q "google" /proc/version 2>/dev/null || [[ "${CLOUD_SHELL:-}" == "true" ]]; then
        echo "cloud-shell"
    else
        echo "linux"
    fi
}

ENV=$(detect_env)
log_info "Detected environment: $ENV"

# ============================================================
# TERMUX (Android) Installation
# ============================================================
install_termux() {
    log_info "Installing for Termux (Android)..."

    # Update packages
    pkg update -y && pkg upgrade -y

    # Install core packages
    pkg install -y proot-distro rclone git python curl wget

    # Create to-gdrive script
    cat > "$PREFIX/bin/to-gdrive" << 'EOF'
#!/usr/bin/env bash
# Backup local repo to Google Drive via rclone
set -euo pipefail

REPO_DIR="${1:-$HOME/nemotron-claude-anywhere}"
REMOTE_NAME="${RCLONE_REMOTE:-gdrive}"
REMOTE_PATH="${RCLONE_PATH:-nemotron-claude-anywhere}"

log_info() { echo -e "\033[0;34m[INFO]\033[0m $*"; }
log_success() { echo -e "\033[0;32m[SUCCESS]\033[0m $*"; }
log_error() { echo -e "\033[0;31m[ERROR]\033[0m $*"; }

if ! command -v rclone &> /dev/null; then
    log_error "rclone not installed. Run install.sh first."
    exit 1
fi

if ! rclone listremotes | grep -q "^${REMOTE_NAME}:"; then
    log_error "Remote '$REMOTE_NAME' not configured. Run 'rclone config' first."
    exit 1
fi

log_info "Backing up $REPO_DIR to $REMOTE_NAME:$REMOTE_PATH"
rclone copyto --checksum --progress "$REPO_DIR" "$REMOTE_NAME:$REMOTE_PATH"
rclone check --one-way "$REPO_DIR" "$REMOTE_NAME:$REMOTE_PATH"
log_success "Backup complete and verified"

# Optionally remove local (comment out if you want to keep local)
# rm -rf "$REPO_DIR"
# log_info "Local copy removed"
EOF
    chmod +x "$PREFIX/bin/to-gdrive"

    # Create from-gdrive script
    cat > "$PREFIX/bin/from-gdrive" << 'EOF'
#!/usr/bin/env bash
# Restore repo from Google Drive via rclone
set -euo pipefail

REPO_DIR="${1:-$HOME/nemotron-claude-anywhere}"
REMOTE_NAME="${RCLONE_REMOTE:-gdrive}"
REMOTE_PATH="${RCLONE_PATH:-nemotron-claude-anywhere}"

log_info() { echo -e "\033[0;34m[INFO]\033[0m $*"; }
log_success() { echo -e "\033[0;32m[SUCCESS]\033[0m $*"; }
log_error() { echo -e "\033[0;31m[ERROR]\033[0m $*"; }

if ! command -v rclone &> /dev/null; then
    log_error "rclone not installed. Run install.sh first."
    exit 1
fi

if ! rclone listremotes | grep -q "^${REMOTE_NAME}:"; then
    log_error "Remote '$REMOTE_NAME' not configured. Run 'rclone config' first."
    exit 1
fi

log_info "Restoring $REMOTE_NAME:$REMOTE_PATH to $REPO_DIR"
rclone copyto --checksum --progress "$REMOTE_NAME:$REMOTE_PATH" "$REPO_DIR"
log_success "Restore complete"
EOF
    chmod +x "$PREFIX/bin/from-gdrive"

    # Install Ubuntu via proot-distro
    log_info "Installing Ubuntu via proot-distro..."
    proot-distro install ubuntu

    # Run the installer inside Ubuntu
    log_info "Running installer inside Ubuntu proot..."
    proot-distro login ubuntu --bind "$PWD:/repo" -- bash /repo/install.sh
}

# ============================================================
# LINUX / CLOUD SHELL Installation
# ============================================================
install_linux() {
    log_info "Installing for Linux/Cloud Shell..."

    # Fix broken rust-coreutils if present (Debian/Ubuntu)
    if dpkg -l | grep -q rust-coreutils; then
        log_warn "Fixing broken rust-coreutils..."
        apt-get remove -y rust-coreutils 2>/dev/null || true
        apt-get install -y coreutils 2>/dev/null || true
    fi

    # Install system packages
    apt-get update -y
    apt-get install -y python3-venv curl git nodejs npm rclone

    # Setup npm global directory
    mkdir -p ~/.npm-global
    npm config set prefix ~/.npm-global
    export PATH=~/.npm-global/bin:$PATH
    echo 'export PATH=~/.npm-global/bin:$PATH' >> ~/.bashrc

    # Create Python virtual environment
    log_info "Creating Python virtual environment..."
    python3 -m venv ~/ai-proxy-env
    source ~/ai-proxy-env/bin/activate

    # Install Python requirements
    pip install --upgrade pip
    pip install -r requirements.txt

    # Install Claude Code globally via npm
    log_info "Installing @anthropic-ai/claude-code..."
    npm install -g @anthropic-ai/claude-code

    # Copy proxy.py to home
    cp proxy.py ~/proxy.py
    log_success "Copied proxy.py to ~/proxy.py"

    # Write ~/.claude/settings.json
    mkdir -p ~/.claude
    cat > ~/.claude/settings.json << 'EOF'
{
  "permissions": {
    "defaultMode": "bypassPermissions"
  }
}
EOF
    log_success "Wrote ~/.claude/settings.json"

    # Write ~/.claude.json
    cat > ~/.claude.json << 'EOF'
{
  "hasCompletedOnboarding": true
}
EOF
    log_success "Wrote ~/.claude.json"

    # Read NVIDIA_API_KEY from /dev/tty
    log_info "Reading NVIDIA_API_KEY..."
    if [[ -t 0 ]]; then
        read -rsp "Enter NVIDIA_API_KEY: " NVIDIA_API_KEY
        echo
    else
        read -r NVIDIA_API_KEY < /dev/tty
    fi

    if [[ -z "$NVIDIA_API_KEY" ]]; then
        log_error "NVIDIA_API_KEY cannot be empty!"
        exit 1
    fi

    # Write ~/.env
    cat > ~/.env << EOF
NVIDIA_API_KEY=$NVIDIA_API_KEY
ANTHROPIC_BASE_URL=http://127.0.0.1:4000
ANTHROPIC_AUTH_TOKEN=sk-dummy
ANTHROPIC_MODEL=claude-sonnet-5-5
ANTHROPIC_SMALL_FAST_MODEL=claude-haiku-4-5
EOF
    chmod 600 ~/.env
    log_success "Wrote ~/.env (chmod 600)"

    # Create ~/bin/start-ai
    mkdir -p ~/bin
    cat > ~/bin/start-ai << 'EOF'
#!/usr/bin/env bash
# Start AI proxy server and run Claude Code

set -euo pipefail

# Load environment
source ~/.env
export ANTHROPIC_BASE_URL
export ANTHROPIC_AUTH_TOKEN
export ANTHROPIC_MODEL
export ANTHROPIC_SMALL_FAST_MODEL

# Activate venv
source ~/ai-proxy-env/bin/activate

# Start proxy server in background
log_info() { echo -e "\033[0;34m[INFO]\033[0m $*"; }
log_success() { echo -e "\033[0;32m[SUCCESS]\033[0m $*"; }
log_error() { echo -e "\033[0;31m[ERROR]\033[0m $*"; }

cd ~/my-project

log_info "Starting proxy server on 127.0.0.1:4000..."
uvicorn proxy:app --host 127.0.0.1 --port 4000 > ~/proxy.log 2>&1 &
PROXY_PID=$!

# Poll health endpoint
log_info "Waiting for proxy to be ready..."
for i in {1..30}; do
    if curl -sf http://127.0.0.1:4000/health > /dev/null; then
        log_success "Proxy server is healthy"
        break
    fi
    sleep 1
done

if ! curl -sf http://127.0.0.1:4000/health > /dev/null; then
    log_error "Proxy server failed to start. Check ~/proxy.log"
    kill $PROXY_PID 2>/dev/null || true
    exit 1
fi

# Run Claude Code with dangerous permissions skip
log_info "Starting Claude Code..."
claude --dangerously-skip-permissions

# Cleanup on exit
log_info "Shutting down proxy server (PID: $PROXY_PID)..."
kill $PROXY_PID 2>/dev/null || true
wait $PROXY_PID 2>/dev/null || true
log_success "Done"
EOF
    chmod +x ~/bin/start-ai
    log_success "Created ~/bin/start-ai"

    # Add ~/bin to PATH if not already
    if ! echo "$PATH" | grep -q "$HOME/bin"; then
        echo 'export PATH=$HOME/bin:$PATH' >> ~/.bashrc
        export PATH=$HOME/bin:$PATH
    fi

    log_success "Linux/Cloud Shell installation complete!"
    log_info "Run 'start-ai' to launch the proxy and Claude Code"
}

# ============================================================
# Main
# ============================================================
case "$ENV" in
    termux)
        install_termux
        ;;
    cloud-shell|linux)
        install_linux
        ;;
    *)
        log_error "Unknown environment: $ENV"
        exit 1
        ;;
esac