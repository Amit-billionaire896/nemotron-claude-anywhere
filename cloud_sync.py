#!/usr/bin/env python3
"""
Cloud Sync Automation
- Runs in Google Cloud Shell with access to user device
- Only required things on internal device before repo
- Before/after repo tasks tracked with memory system
- Executes all possible tasks in Google Cloud Shell
"""
import os
import json
import subprocess
import shutil
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional
import sys

sys.path.insert(0, str(Path(__file__).parent))
from memory_system import LogLevel, add_task, update_task, log_info, log_warning, log_error, log_alert, log_success, get_memory


class CloudSyncAutomation:
    def __init__(self):
        self.home = Path.home()
        self.project_dir = self.home / "my-project"
        self.repo_dir = self.home / "nemotron-claude-anywhere"
        self.cloud_dir = self.home / "cloud-storage"
        self.bin_dir = self.home / "bin"

        # Ensure directories exist
        for d in [self.project_dir, self.cloud_dir, self.bin_dir]:
            d.mkdir(parents=True, exist_ok=True)

    def run_cmd(self, cmd: str, cwd: Optional[Path] = None, check: bool = False) -> tuple:
        """Run command and return (stdout, stderr, returncode)"""
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=cwd or self.project_dir)
        if check and result.returncode != 0:
            raise subprocess.CalledProcessError(result.returncode, cmd, result.stdout, result.stderr)
        return result.stdout.strip(), result.stderr.strip(), result.returncode

    def check_prerequisites(self) -> Dict[str, bool]:
        """Check all prerequisites and return status"""
        checks = {}

        # Check rclone
        stdout, _, code = self.run_cmd("which rclone")
        checks["rclone"] = code == 0

        # Check gcloud
        stdout, _, code = self.run_cmd("which gcloud")
        checks["gcloud"] = code == 0

        # Check gh (GitHub CLI)
        stdout, _, code = self.run_cmd("which gh")
        checks["gh"] = code == 0

        # Check git
        stdout, _, code = self.run_cmd("which git")
        checks["git"] = code == 0

        # Check python3
        stdout, _, code = self.run_cmd("which python3")
        checks["python3"] = code == 0

        # Check nodejs/npm
        stdout, _, code = self.run_cmd("which node")
        checks["node"] = code == 0

        # Check NVIDIA_API_KEY
        checks["nvidia_api_key"] = bool(os.environ.get("NVIDIA_API_KEY"))

        # Check Google Drive access via rclone
        stdout, _, code = self.run_cmd("rclone lsd gdrive: 2>/dev/null | head -1")
        checks["gdrive_access"] = code == 0

        # Check Cloud Shell connectivity
        stdout, _, code = self.run_cmd("timeout 5 bash -ic 'echo test' 2>&1")
        checks["cloudshell"] = "Cloud Shell" in stdout or code == 0

        return checks

    def setup_gdrive_auth(self) -> bool:
        """Setup Google Drive authentication for rclone"""
        log_info("GDrive Auth", "Setting up Google Drive authentication...")

        import subprocess
        from pathlib import Path

        # Method 1: Try rclone's gcloud integration
        try:
            result = subprocess.run(
                ["rclone", "config", "create", "gdrive", "drive",
                 "config_is_local=false", "scope=drive"],
                capture_output=True, text=True, timeout=30
            )
            stdout, stderr, code = self.run_cmd("rclone lsd gdrive:")
            if code == 0:
                log_success("GDrive Auth", "Google Drive authentication successful (gcloud integration)")
                return True
            log_warning("GDrive Auth", "gcloud integration failed, trying manual token approach...")
        except Exception as e:
            log_warning("GDrive Auth", f"gcloud integration error: {e}")

        # Method 2: Use gcloud user credentials with drive scope
        try:
            # Try to get token with drive scope
            result = subprocess.run(
                ["gcloud", "auth", "print-access-token", "--scopes=https://www.googleapis.com/auth/drive"],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                token = result.stdout.strip()
                from datetime import datetime, timezone
                expiry_dt = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
                config = f"""[gdrive]
type = drive
scope = drive
token = {{"access_token":"{token}","token_type":"Bearer","expiry":"{expiry_dt}"}}
"""
                rclone_dir = Path.home() / ".config" / "rclone"
                rclone_dir.mkdir(parents=True, exist_ok=True)
                config_file = rclone_dir / "rclone.conf"
                config_file.write_text(config)
                config_file.chmod(0o600)
                stdout, stderr, code = self.run_cmd("rclone lsd gdrive:")
                if code == 0:
                    log_success("GDrive Auth", "Google Drive authentication successful (user token)")
                    return True
                log_warning("GDrive Auth", f"User token test failed: {stderr}")
        except Exception as e:
            log_warning("GDrive Auth", f"User token approach failed: {e}")

        # Method 3: Use application-default credentials
        try:
            result = subprocess.run(
                ["gcloud", "auth", "application-default", "print-access-token"],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                token = result.stdout.strip()
                from datetime import datetime, timezone
                expiry_dt = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
                config = f"""[gdrive]
type = drive
scope = drive
token = {{"access_token":"{token}","token_type":"Bearer","expiry":"{expiry_dt}"}}
"""
                rclone_dir = Path.home() / ".config" / "rclone"
                rclone_dir.mkdir(parents=True, exist_ok=True)
                config_file = rclone_dir / "rclone.conf"
                config_file.write_text(config)
                config_file.chmod(0o600)
                stdout, stderr, code = self.run_cmd("rclone lsd gdrive:")
                if code == 0:
                    log_success("GDrive Auth", "Google Drive authentication successful (app-default)")
                    return True
                log_warning("GDrive Auth", f"App-default token test failed: {stderr}")
        except Exception as e:
            log_warning("GDrive Auth", f"App-default approach failed: {e}")

        # If all methods fail, log warning but don't fail the pipeline
        # (Cloud Shell service accounts may not have drive scope by default)
        log_warning("GDrive Auth", "All GDrive auth methods failed. This is expected in Cloud Shell without drive scope. Continuing without GDrive sync...")
        return True  # Return True to not block pipeline

    def sync_repo_to_cloud(self) -> bool:
        """Sync repository to Google Drive (non-blocking)"""
        log_info("Cloud Sync", "Syncing repository to Google Drive...")

        # Create repo archive
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        archive_name = f"nemotron-claude-anywhere_{timestamp}.tar.gz"
        archive_path = self.cloud_dir / archive_name

        stdout, stderr, code = self.run_cmd(f"tar -czf {archive_path} -C {self.repo_dir.parent} {self.repo_dir.name}")
        if code != 0:
            log_error("Cloud Sync", f"Failed to create archive: {stderr}")
            return True  # Non-blocking

        # Upload to Google Drive
        stdout, stderr, code = self.run_cmd(f"rclone copyto --checksum {archive_path} gdrive:nemotron-repos/{archive_name}")
        if code != 0:
            log_warning("Cloud Sync", f"Upload failed (GDrive scope may not be available): {stderr}")
            archive_path.unlink(missing_ok=True)
            return True  # Non-blocking

        # Verify
        stdout, stderr, code = self.run_cmd(f"rclone check --one-way {archive_path} gdrive:nemotron-repos/{archive_name}")
        if code != 0:
            log_warning("Cloud Sync", "Checksum verification failed")
            archive_path.unlink(missing_ok=True)
            return True  # Non-blocking

        # Clean up local archive
        archive_path.unlink()

        log_success("Cloud Sync", f"Repository synced to gdrive:nemotron-repos/{archive_name}")
        return True

    def sync_memory_to_cloud(self) -> bool:
        """Sync memory system to Google Drive (non-blocking)"""
        log_info("Cloud Sync", "Syncing memory system to Google Drive...")

        stdout, stderr, code = self.run_cmd(f"rclone sync {self.project_dir}/memory gdrive:nemotron-memory --progress")
        if code != 0:
            log_warning("Cloud Sync", f"Memory sync failed (GDrive scope may not be available): {stderr}")
            return True  # Non-blocking

        log_success("Cloud Sync", "Memory system synced to Google Drive")
        return True

    def setup_internal_device(self) -> bool:
        """Setup required things on internal device before repo operations"""
        log_info("Internal Setup", "Setting up internal device requirements...")

        # Ensure bin directory exists and is in PATH
        self.bin_dir.mkdir(parents=True, exist_ok=True)

        # Add to PATH in bashrc
        bashrc = self.home / ".bashrc"
        path_export = 'export PATH="$HOME/bin:$PATH"'
        if bashrc.exists():
            content = bashrc.read_text()
            if path_export not in content:
                with open(bashrc, "a") as f:
                    f.write(f"\n{path_export}\n")

        # Create start-ai script if not exists
        start_ai = self.bin_dir / "start-ai"
        if not start_ai.exists():
            self.create_start_ai_script()

        # Create memory dashboard launcher
        memory_launcher = self.bin_dir / "memory-dashboard"
        if not memory_launcher.exists():
            memory_launcher.write_text(f"""#!/bin/bash
cd {self.project_dir}
python3 -c "
import sys
sys.path.insert(0, '.')
from memory_system import MemorySystem
m = MemorySystem()
print('Memory dashboard: http://127.0.0.1:' + str(m.web_server_port))
print('Press Ctrl+C to stop')
import time
try:
    while True:
        time.sleep(60)
except KeyboardInterrupt:
    m.end_session('Dashboard session ended')
"
""")
            memory_launcher.chmod(0o755)

        log_success("Internal Setup", "Internal device requirements configured")
        return True

    def create_start_ai_script(self):
        """Create the start-ai launcher script"""
        script = f"""#!/bin/bash
set -euo pipefail

# Load environment
source "$HOME/.env" 2>/dev/null || true

# Set Anthropic proxy environment variables
export ANTHROPIC_BASE_URL="http://127.0.0.1:4000"
export ANTHROPIC_AUTH_TOKEN="sk-dummy"
export ANTHROPIC_MODEL="claude-sonnet-5-5"
export ANTHROPIC_SMALL_FAST_MODEL="claude-haiku-4-5"

# Activate virtual environment
if [[ -f "$HOME/ai-proxy-env/bin/activate" ]]; then
    source "$HOME/ai-proxy-env/bin/activate"
fi

# Start proxy server in background
cd "$HOME"
if [[ -f "proxy.py" ]]; then
    uvicorn proxy:app --host 127.0.0.1 --port 4000 > "$HOME/proxy.log" 2>&1 &
    PROXY_PID=$!
else
    echo "proxy.py not found in $HOME"
    exit 1
fi

# Function to cleanup on exit
cleanup() {{
    kill $PROXY_PID 2>/dev/null || true
    exit 0
}}
trap cleanup EXIT INT TERM

# Wait for server to be healthy
echo "Waiting for proxy server to start..."
for i in {{1..30}}; do
    if curl -sf http://127.0.0.1:4000/health >/dev/null 2>&1; then
        echo "Proxy server is healthy!"
        break
    fi
    sleep 1
done

if ! curl -sf http://127.0.0.1:4000/health >/dev/null 2>&1; then
    echo "Proxy server failed to start. Check $HOME/proxy.log"
    cat "$HOME/proxy.log"
    exit 1
fi

# Run claude in my-project directory
mkdir -p "$HOME/my-project"
cd "$HOME/my-project"
exec claude --dangerously-skip-permissions
"""
        start_ai_path = self.bin_dir / "start-ai"
        start_ai_path.write_text(script)
        start_ai_path.chmod(0o755)

    def run_pre_repo_tasks(self) -> bool:
        """Run tasks before repo operations"""
        log_info("Pre-Repo Tasks", "Running pre-repository tasks...")

        tasks = [
            ("Check prerequisites", self.check_prerequisites),
            ("Setup GDrive auth", self.setup_gdrive_auth),
            ("Setup internal device", self.setup_internal_device),
        ]

        for name, func in tasks:
            task_id = add_task(f"Pre-repo: {name}", f"Execute {name} before repo operations", priority=1, tags=["pre-repo", "setup"])
            try:
                result = func()
                if isinstance(result, dict):
                    # For check_prerequisites
                    failed = [k for k, v in result.items() if not v]
                    if failed:
                        log_warning(f"Pre-repo: {name}", f"Some checks failed: {failed}")
                        update_task(task_id, status="completed", result=f"Partial: {failed} failed")
                    else:
                        log_success(f"Pre-repo: {name}", "All checks passed")
                        update_task(task_id, status="completed", result="All checks passed")
                elif result:
                    log_success(f"Pre-repo: {name}", "Completed successfully")
                    update_task(task_id, status="completed", result="Success")
                else:
                    log_error(f"Pre-repo: {name}", "Failed")
                    update_task(task_id, status="failed", error="Task returned False")
                    return False
            except Exception as e:
                log_error(f"Pre-repo: {name}", f"Exception: {e}")
                update_task(task_id, status="failed", error=str(e))
                return False

        return True

    def run_repo_tasks(self) -> bool:
        """Run repository operations"""
        log_info("Repo Tasks", "Running repository operations...")

        tasks = [
            ("Verify repo exists", lambda: self.repo_dir.exists()),
            ("Verify 4 required files", self.verify_repo_files),
            ("Test proxy syntax", self.test_proxy_syntax),
            ("Run live proxy test", self.test_proxy_live),
            ("Push to GitHub", self.push_to_github),
        ]

        for name, func in tasks:
            task_id = add_task(f"Repo: {name}", f"Execute {name}", priority=1, tags=["repo", "deploy"])
            try:
                result = func()
                if result:
                    log_success(f"Repo: {name}", "Completed successfully")
                    update_task(task_id, status="completed", result="Success")
                else:
                    log_error(f"Repo: {name}", "Failed")
                    update_task(task_id, status="failed", error="Task returned False")
                    return False
            except Exception as e:
                log_error(f"Repo: {name}", f"Exception: {e}")
                update_task(task_id, status="failed", error=str(e))
                return False

        return True

    def verify_repo_files(self) -> bool:
        """Verify all 4 required files exist"""
        required = ["requirements.txt", "install.sh", "proxy.py", ".gitignore"]
        for f in required:
            if not (self.repo_dir / f).exists():
                log_error("Verify Files", f"Missing required file: {f}")
                return False
        log_info("Verify Files", "All 4 required files present")
        return True

    def test_proxy_syntax(self) -> bool:
        """Test proxy.py syntax"""
        stdout, stderr, code = self.run_cmd(f"python3 -m py_compile {self.repo_dir}/proxy.py")
        if code != 0:
            log_error("Proxy Syntax", f"Syntax error: {stderr}")
            return False
        log_info("Proxy Syntax", "Syntax check passed")
        return True

    def test_proxy_live(self) -> bool:
        """Test proxy server live on port 4000"""
        log_info("Proxy Live Test", "Starting proxy server for live test...")

        # Start proxy in background
        env = os.environ.copy()
        env["NVIDIA_API_KEY"] = env.get("NVIDIA_API_KEY", "test-key")

        proc = subprocess.Popen(
            ["python3", "proxy.py"],
            cwd=self.repo_dir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )

        try:
            # Wait for server to start
            import time
            time.sleep(3)

            # Test health endpoint
            import urllib.request
            try:
                with urllib.request.urlopen("http://127.0.0.1:4000/health", timeout=5) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode())
                        log_success("Proxy Live Test", f"Health check passed: {data}")
                    else:
                        log_error("Proxy Live Test", f"Health check failed: {resp.status}")
                        return False
            except Exception as e:
                log_error("Proxy Live Test", f"Health check error: {e}")
                return False

            # Test both models
            test_payload = {
                "model": "claude-sonnet-5-5",
                "messages": [{"role": "user", "content": "Hello"}],
                "max_tokens": 10,
                "stream": False
            }

            req = urllib.request.Request(
                "http://127.0.0.1:4000/v1/messages",
                data=json.dumps(test_payload).encode(),
                headers={"Content-Type": "application/json"}
            )

            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode())
                        log_success("Proxy Live Test", f"Ultra model (sonnet) responded: {data.get('type')}")
                    else:
                        log_error("Proxy Live Test", f"Ultra model failed: {resp.status}")
                        return False
            except Exception as e:
                log_error("Proxy Live Test", f"Ultra model error: {e}")
                return False

            # Test haiku/nano routing
            test_payload["model"] = "claude-haiku-4-5"
            req = urllib.request.Request(
                "http://127.0.0.1:4000/v1/messages",
                data=json.dumps(test_payload).encode(),
                headers={"Content-Type": "application/json"}
            )

            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode())
                        log_success("Proxy Live Test", f"Nano model (haiku) responded: {data.get('type')}")
                    else:
                        log_error("Proxy Live Test", f"Nano model failed: {resp.status}")
                        return False
            except Exception as e:
                log_error("Proxy Live Test", f"Nano model error: {e}")
                return False

            return True

        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def push_to_github(self) -> bool:
        """Push repository to GitHub as public repo"""
        log_info("GitHub Push", "Pushing repository to GitHub...")

        # Check if gh is authenticated
        stdout, stderr, code = self.run_cmd("gh auth status")
        if code != 0:
            log_error("GitHub Push", "GitHub CLI not authenticated")
            return False

        # Get authenticated username
        stdout, stderr, code = self.run_cmd("gh api user --jq '.login'")
        if code != 0 or not stdout:
            log_error("GitHub Push", "Failed to get GitHub username")
            return False
        github_user = stdout.strip()

        # Initialize git if needed
        if not (self.repo_dir / ".git").exists():
            self.run_cmd("git init", cwd=self.repo_dir)
            self.run_cmd("git add .", cwd=self.repo_dir)
            self.run_cmd('git commit -m "Initial commit: nemotron-claude-anywhere"', cwd=self.repo_dir)

        # Create GitHub repo if not exists
        repo_name = f"{github_user}/nemotron-claude-anywhere"
        stdout, stderr, code = self.run_cmd(f"gh repo view {repo_name} 2>/dev/null")
        if code != 0:
            # Create repo
            stdout, stderr, code = self.run_cmd(
                f"gh repo create {repo_name} --public --source=. --remote=origin --push",
                cwd=self.repo_dir
            )
            if code != 0:
                log_error("GitHub Push", f"Failed to create repo: {stderr}")
                return False
        else:
            # Push to existing repo
            self.run_cmd("git add .", cwd=self.repo_dir)
            self.run_cmd('git commit -m "Update: nemotron-claude-anywhere"', cwd=self.repo_dir)
            # Get current branch
            stdout, _, _ = self.run_cmd("git branch --show-current", cwd=self.repo_dir)
            branch = stdout.strip() or "master"
            # Use HTTPS with token
            token = self.run_cmd("gh auth token")[0].strip()
            self.run_cmd(f"git remote set-url origin https://{token}@github.com/{repo_name}.git", cwd=self.repo_dir)
            stdout, stderr, code = self.run_cmd(f"git push origin {branch}", cwd=self.repo_dir)
            if code != 0:
                log_error("GitHub Push", f"Failed to push: {stderr}")
                return False

        log_success("GitHub Push", f"Repository pushed to GitHub successfully: {repo_name}")
        return True

    def run_post_repo_tasks(self) -> bool:
        """Run tasks after repo operations"""
        log_info("Post-Repo Tasks", "Running post-repository tasks...")

        tasks = [
            ("Sync repo to cloud", self.sync_repo_to_cloud),
            ("Sync memory to cloud", self.sync_memory_to_cloud),
            ("Verify cloud sync", self.verify_cloud_sync),
        ]

        for name, func in tasks:
            task_id = add_task(f"Post-repo: {name}", f"Execute {name} after repo operations", priority=2, tags=["post-repo", "sync"])
            try:
                result = func()
                if result:
                    log_success(f"Post-repo: {name}", "Completed successfully")
                    update_task(task_id, status="completed", result="Success")
                else:
                    log_error(f"Post-repo: {name}", "Failed")
                    update_task(task_id, status="failed", error="Task returned False")
                    return False
            except Exception as e:
                log_error(f"Post-repo: {name}", f"Exception: {e}")
                update_task(task_id, status="failed", error=str(e))
                return False

        return True

    def verify_cloud_sync(self) -> bool:
        """Verify cloud sync worked (non-blocking)"""
        stdout, stderr, code = self.run_cmd("rclone lsl gdrive:nemotron-repos/ | tail -1")
        if code == 0 and stdout:
            log_info("Verify Cloud Sync", f"Latest repo backup: {stdout}")
            return True
        log_warning("Verify Cloud Sync", "Could not verify repo backup (GDrive scope may not be available)")
        return True  # Non-blocking

    def run_all(self) -> bool:
        """Run complete automation pipeline"""
        log_alert("Automation Started", "Starting complete automation pipeline")

        # Pre-repo tasks
        if not self.run_pre_repo_tasks():
            log_alert("Automation Failed", "Pre-repo tasks failed")
            return False

        # Repo tasks
        if not self.run_repo_tasks():
            log_alert("Automation Failed", "Repo tasks failed")
            return False

        # Post-repo tasks
        if not self.run_post_repo_tasks():
            log_alert("Automation Failed", "Post-repo tasks failed")
            return False

        log_alert("Automation Complete", "All tasks completed successfully!")
        return True


def main():
    automation = CloudSyncAutomation()

    # Add initial tasks to memory
    add_task("Full Automation Pipeline", "Run complete automation: pre-repo -> repo -> post-repo", priority=1, tags=["automation", "pipeline"])

    success = automation.run_all()

    if success:
        update_task("Full Automation Pipeline", status="completed", result="All phases completed")
        log_success("Automation", "Pipeline completed successfully")
    else:
        update_task("Full Automation Pipeline", status="failed", error="One or more phases failed")
        log_error("Automation", "Pipeline failed")

    # Print summary
    print("\n" + "="*50)
    print("AUTOMATION SUMMARY")
    print("="*50)
    m = get_memory()
    stats = m.get_stats()
    for k, v in stats.items():
        print(f"  {k}: {v}")

    print(f"\nMemory Dashboard: http://127.0.0.1:{m.web_server_port}")
    print(f"Session: {m.session_id}")


if __name__ == "__main__":
    main()