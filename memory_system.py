#!/usr/bin/env python3
"""
Advanced Memory System with Local Web UI
- Persists across sessions (like Obsidian)
- Local hosted website to view memory without terminal
- Google Drive sync for all outputs
- Alerts/warnings/errors for task tracking
"""
import os
import json
import sqlite3
import hashlib
import shutil
import subprocess
import uuid
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, asdict
from enum import Enum
import threading
import time


class LogLevel(Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    ALERT = "alert"
    SUCCESS = "success"


@dataclass
class MemoryEntry:
    id: str
    timestamp: str
    session_id: str
    type: str  # task, output, error, warning, alert, note
    title: str
    content: str
    tags: List[str]
    project: str
    status: str  # pending, in_progress, completed, failed
    metadata: Dict[str, Any]


@dataclass
class Task:
    id: str
    timestamp: str
    session_id: str
    title: str
    description: str
    status: str  # pending, in_progress, completed, failed
    priority: int  # 1=high, 2=medium, 3=low
    tags: List[str]
    project: str
    dependencies: List[str]
    result: Optional[str] = None
    error: Optional[str] = None


class MemorySystem:
    def __init__(self, base_dir: Path = None):
        self.base_dir = base_dir or Path.home() / "my-project"
        self.memory_dir = self.base_dir / "memory"
        self.db_path = self.memory_dir / "memory.db"
        self.cloud_dir = self.base_dir / "cloud-storage"
        self.logs_dir = self.base_dir / "logs"
        self.web_dir = self.memory_dir / "web"
        self.session_id = self._generate_session_id()

        # Create directories
        for d in [self.memory_dir, self.cloud_dir, self.logs_dir, self.web_dir]:
            d.mkdir(parents=True, exist_ok=True)

        # Initialize database
        self._init_db()

        # Start web server in background
        self.web_server_thread = None
        self.web_server_port = 8765
        self._start_web_server()

    def _generate_session_id(self) -> str:
        return f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{hashlib.md5(str(time.time()).encode()).hexdigest()[:8]}"

    def _init_db(self):
        """Initialize SQLite database for memory persistence"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # Memory entries table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS memory_entries (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                session_id TEXT NOT NULL,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                tags TEXT NOT NULL,
                project TEXT NOT NULL,
                status TEXT NOT NULL,
                metadata TEXT NOT NULL
            )
        """)

        # Tasks table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                session_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL,
                priority INTEGER NOT NULL,
                tags TEXT NOT NULL,
                project TEXT NOT NULL,
                dependencies TEXT NOT NULL,
                result TEXT,
                error TEXT
            )
        """)

        # Sessions table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                start_time TEXT NOT NULL,
                end_time TEXT,
                project TEXT NOT NULL,
                summary TEXT
            )
        """)

        # Alerts table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                session_id TEXT NOT NULL,
                level TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                acknowledged BOOLEAN DEFAULT FALSE
            )
        """)

        conn.commit()
        conn.close()

        # Register this session
        self._register_session()

    def _register_session(self):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO sessions (id, start_time, project, summary)
            VALUES (?, ?, ?, ?)
        """, (self.session_id, datetime.now().isoformat(), "nemotron-claude-anywhere", "Auto-created session"))
        conn.commit()
        conn.close()

    def _start_web_server(self):
        """Start the local web UI server in background"""
        try:
            from http.server import HTTPServer, SimpleHTTPRequestHandler
            import socketserver

            class MemoryHandler(SimpleHTTPRequestHandler):
                def __init__(self, *args, memory_system=None, **kwargs):
                    self.memory_system = memory_system
                    super().__init__(*args, **kwargs)

                def do_GET(self):
                    if self.path == "/" or self.path == "/index.html":
                        self.send_response(200)
                        self.send_header("Content-type", "text/html")
                        self.end_headers()
                        self.wfile.write(self.memory_system._generate_web_ui().encode())
                    elif self.path == "/api/memory":
                        self.send_response(200)
                        self.send_header("Content-type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps(self.memory_system.get_all_memory()).encode())
                    elif self.path == "/api/tasks":
                        self.send_response(200)
                        self.send_header("Content-type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps(self.memory_system.get_all_tasks()).encode())
                    elif self.path == "/api/alerts":
                        self.send_response(200)
                        self.send_header("Content-type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps(self.memory_system.get_all_alerts()).encode())
                    elif self.path == "/api/sessions":
                        self.send_response(200)
                        self.send_header("Content-type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps(self.memory_system.get_all_sessions()).encode())
                    elif self.path == "/api/stats":
                        self.send_response(200)
                        self.send_header("Content-type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps(self.memory_system.get_stats()).encode())
                    elif self.path.startswith("/api/acknowledge/"):
                        alert_id = self.path.split("/")[-1]
                        self.memory_system.acknowledge_alert(alert_id)
                        self.send_response(200)
                        self.send_header("Content-type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"success": True}).encode())
                    else:
                        self.send_response(404)
                        self.end_headers()

                def log_message(self, format, *args):
                    pass  # Suppress default logging

            def run_server():
                handler = lambda *args, **kwargs: MemoryHandler(*args, memory_system=self, **kwargs)
                # Allow address reuse to avoid "Address already in use" errors
                socketserver.TCPServer.allow_reuse_address = True
                with socketserver.TCPServer(("127.0.0.1", self.web_server_port), handler) as httpd:
                    httpd.serve_forever()

            self.web_server_thread = threading.Thread(target=run_server, daemon=True)
            self.web_server_thread.start()
            time.sleep(0.5)  # Give server time to start
            print(f"Memory web UI started at http://127.0.0.1:{self.web_server_port}")
        except Exception as e:
            print(f"Failed to start web server: {e}")

    def _generate_web_ui(self) -> str:
        """Generate the Obsidian-like web UI"""
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Memory System - Nemotron Claude Anywhere</title>
    <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #1e1e1e; color: #d4d4d4; min-height: 100vh; }}
        .header {{ background: #252526; border-bottom: 1px solid #3c3c3c; padding: 12px 20px; display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 100; }}
        .header h1 {{ font-size: 1.2rem; font-weight: 600; color: #fff; }}
        .header .session-info {{ font-size: 0.85rem; color: #888; }}
        .container {{ display: flex; height: calc(100vh - 50px); }}
        .sidebar {{ width: 280px; background: #252526; border-right: 1px solid #3c3c3c; display: flex; flex-direction: column; overflow-y: auto; }}
        .sidebar-section {{ padding: 12px 16px; border-bottom: 1px solid #3c3c3c; }}
        .sidebar-section h3 {{ font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.5px; color: #888; margin-bottom: 8px; }}
        .sidebar-item {{ padding: 8px 12px; margin: 4px 0; border-radius: 4px; cursor: pointer; transition: background 0.15s; font-size: 0.9rem; }}
        .sidebar-item:hover {{ background: #37373d; }}
        .sidebar-item.active {{ background: #094771; color: #fff; }}
        .sidebar-item .meta {{ font-size: 0.75rem; color: #888; margin-top: 2px; }}
        .main {{ flex: 1; overflow-y: auto; padding: 20px; }}
        .panel {{ background: #252526; border: 1px solid #3c3c3c; border-radius: 6px; margin-bottom: 20px; overflow: hidden; }}
        .panel-header {{ background: #2d2d2d; border-bottom: 1px solid #3c3c3c; padding: 12px 16px; display: flex; justify-content: space-between; align-items: center; }}
        .panel-header h2 {{ font-size: 1rem; font-weight: 600; }}
        .panel-content {{ padding: 16px; }}
        .entry {{ border-bottom: 1px solid #3c3c3c; padding: 12px 0; }}
        .entry:last-child {{ border-bottom: none; }}
        .entry-header {{ display: flex; gap: 8px; align-items: center; margin-bottom: 8px; flex-wrap: wrap; }}
        .badge {{ padding: 2px 8px; border-radius: 3px; font-size: 0.7rem; font-weight: 600; text-transform: uppercase; }}
        .badge-task {{ background: #1e3a5f; color: #4ec9b0; }}
        .badge-output {{ background: #1e3a5f; color: #9cdcfe; }}
        .badge-error {{ background: #5a1e1e; color: #f44747; }}
        .badge-warning {{ background: #5a4a1e; color: #cca700; }}
        .badge-alert {{ background: #5a1e3a; color: #ff6b6b; }}
        .badge-success {{ background: #1e4a1e; color: #4ec9b0; }}
        .badge-note {{ background: #3a3a1e; color: #dcdcaa; }}
        .entry-title {{ font-weight: 600; font-size: 0.95rem; }}
        .entry-meta {{ font-size: 0.75rem; color: #888; margin-left: auto; }}
        .entry-content {{ font-size: 0.9rem; line-height: 1.5; white-space: pre-wrap; word-wrap: break-word; }}
        .entry-tags {{ display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }}
        .tag {{ background: #3c3c3c; padding: 2px 8px; border-radius: 3px; font-size: 0.7rem; color: #ccc; }}
        .stats-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }}
        .stat-card {{ background: #2d2d2d; border: 1px solid #3c3c3c; border-radius: 6px; padding: 16px; text-align: center; }}
        .stat-value {{ font-size: 2rem; font-weight: 700; color: #4ec9b0; }}
        .stat-label {{ font-size: 0.8rem; color: #888; margin-top: 4px; }}
        .alert-item {{ padding: 12px; border-left: 3px solid; margin-bottom: 8px; background: #2d2d2d; border-radius: 0 4px 4px 0; }}
        .alert-error {{ border-color: #f44747; }}
        .alert-warning {{ border-color: #cca700; }}
        .alert-alert {{ border-color: #ff6b6b; }}
        .alert-info {{ border-color: #4ec9b0; }}
        .alert-header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px; }}
        .alert-title {{ font-weight: 600; }}
        .alert-time {{ font-size: 0.75rem; color: #888; }}
        .alert-message {{ font-size: 0.85rem; color: #ccc; }}
        .btn-ack {{ background: #3c3c3c; border: none; color: #ccc; padding: 4px 12px; border-radius: 3px; cursor: pointer; font-size: 0.75rem; }}
        .btn-ack:hover {{ background: #4c4c4c; }}
        .empty-state {{ text-align: center; padding: 40px; color: #666; }}
        .progress-bar {{ height: 4px; background: #3c3c3c; border-radius: 2px; overflow: hidden; margin-top: 8px; }}
        .progress-fill {{ height: 100%; background: #4ec9b0; transition: width 0.3s; }}
        @media (max-width: 768px) {{
            .container {{ flex-direction: column; }}
            .sidebar {{ width: 100%; max-height: 300px; }}
        }}
    </style>
</head>
<body>
    <div class="header">
        <h1>🧠 Memory System</h1>
        <div class="session-info">Session: {self.session_id} | <a href="http://127.0.0.1:{self.web_server_port}" style="color: #4ec9b0;">Open in new tab</a></div>
    </div>
    <div class="container">
        <div class="sidebar">
            <div class="sidebar-section">
                <h3>Navigation</h3>
                <div class="sidebar-item active" onclick="showPanel('dashboard')">📊 Dashboard</div>
                <div class="sidebar-item" onclick="showPanel('tasks')">✅ Tasks</div>
                <div class="sidebar-item" onclick="showPanel('memory')">📝 Memory Entries</div>
                <div class="sidebar-item" onclick="showPanel('alerts')">⚠️ Alerts</div>
                <div class="sidebar-item" onclick="showPanel('sessions')">🕐 Sessions</div>
            </div>
            <div class="sidebar-section">
                <h3>Quick Stats</h3>
                <div id="quick-stats" class="sidebar-item">Loading...</div>
            </div>
        </div>
        <div class="main">
            <div id="panel-dashboard" class="panel" style="display: block;">
                <div class="panel-header"><h2>Dashboard</h2></div>
                <div class="panel-content">
                    <div class="stats-grid" id="stats-grid">Loading...</div>
                    <div style="margin-top: 20px;">
                        <h3 style="margin-bottom: 12px;">Recent Activity</h3>
                        <div id="recent-activity">Loading...</div>
                    </div>
                </div>
            </div>
            <div id="panel-tasks" class="panel" style="display: none;">
                <div class="panel-header"><h2>Tasks</h2></div>
                <div class="panel-content" id="tasks-content">Loading...</div>
            </div>
            <div id="panel-memory" class="panel" style="display: none;">
                <div class="panel-header"><h2>Memory Entries</h2></div>
                <div class="panel-content" id="memory-content">Loading...</div>
            </div>
            <div id="panel-alerts" class="panel" style="display: none;">
                <div class="panel-header"><h2>Alerts & Warnings</h2></div>
                <div class="panel-content" id="alerts-content">Loading...</div>
            </div>
            <div id="panel-sessions" class="panel" style="display: none;">
                <div class="panel-header"><h2>Sessions</h2></div>
                <div class="panel-content" id="sessions-content">Loading...</div>
            </div>
        </div>
    </div>
    <script>
        let currentPanel = 'dashboard';
        async function fetchJSON(url) {{
            const res = await fetch(url);
            return res.json();
        }}
        function showPanel(panel) {{
            currentPanel = panel;
            document.querySelectorAll('.sidebar-item').forEach(el => el.classList.remove('active'));
            event.target.classList.add('active');
            document.querySelectorAll('[id^="panel-"]').forEach(el => el.style.display = 'none');
            document.getElementById('panel-' + panel).style.display = 'block';
            loadPanel(panel);
        }}
        async function loadPanel(panel) {{
            switch(panel) {{
                case 'dashboard': await loadDashboard(); break;
                case 'tasks': await loadTasks(); break;
                case 'memory': await loadMemory(); break;
                case 'alerts': await loadAlerts(); break;
                case 'sessions': await loadSessions(); break;
            }}
            await loadQuickStats();
        }}
        async function loadQuickStats() {{
            const stats = await fetchJSON('/api/stats');
            document.getElementById('quick-stats').innerHTML = `
                <strong>Entries:</strong> ${{stats.memory_entries}} |
                <strong>Tasks:</strong> ${{stats.tasks}} |
                <strong>Alerts:</strong> ${{stats.alerts_unack}} unacked
            `;
        }}
        async function loadDashboard() {{
            const [stats, memory, tasks, alerts] = await Promise.all([
                fetchJSON('/api/stats'),
                fetchJSON('/api/memory'),
                fetchJSON('/api/tasks'),
                fetchJSON('/api/alerts')
            ]);
            document.getElementById('stats-grid').innerHTML = `
                <div class="stat-card"><div class="stat-value">${{stats.memory_entries}}</div><div class="stat-label">Memory Entries</div></div>
                <div class="stat-card"><div class="stat-value">${{stats.tasks_total}}</div><div class="stat-label">Total Tasks</div></div>
                <div class="stat-card"><div class="stat-value">${{stats.tasks_completed}}</div><div class="stat-label">Completed</div></div>
                <div class="stat-card"><div class="stat-value">${{stats.tasks_in_progress}}</div><div class="stat-label">In Progress</div></div>
                <div class="stat-card"><div class="stat-value">${{stats.alerts_unack}}</div><div class="stat-label">Unacknowledged Alerts</div></div>
                <div class="stat-card"><div class="stat-value">${{stats.sessions}}</div><div class="stat-label">Sessions</div></div>
            `;
            const recent = [...memory.slice(-5), ...tasks.slice(-5)].sort((a,b) => new Date(b.timestamp) - new Date(a.timestamp)).slice(0, 10);
            document.getElementById('recent-activity').innerHTML = recent.map(r => `
                <div class="entry">
                    <div class="entry-header">
                        <span class="badge badge-${{r.type || r.status}}">${{r.type || r.status}}</span>
                        <span class="entry-title">${{r.title}}</span>
                        <span class="entry-meta">${{new Date(r.timestamp).toLocaleString()}}</span>
                    </div>
                    <div class="entry-content">${{r.content || r.description || r.error || ''}}</div>
                </div>
            `).join('') || '<div class="empty-state">No recent activity</div>';
        }}
        async function loadTasks() {{
            const tasks = await fetchJSON('/api/tasks');
            document.getElementById('tasks-content').innerHTML = tasks.map(t => `
                <div class="entry">
                    <div class="entry-header">
                        <span class="badge badge-${{t.status}}">${{t.status}}</span>
                        <span class="entry-title">${{t.title}}</span>
                        <span class="entry-meta">Priority: ${{t.priority}} | ${{new Date(t.timestamp).toLocaleString()}}</span>
                    </div>
                    <div class="entry-content">${{t.description}}</div>
                    <div class="entry-tags">${{t.tags.map(tag => `<span class="tag">${{tag}}</span>`).join('')}}</div>
                    ${{t.result ? `<div style="margin-top:8px;color:#4ec9b0;">Result: ${{t.result}}</div>` : ''}}
                    ${{t.error ? `<div style="margin-top:8px;color:#f44747;">Error: ${{t.error}}</div>` : ''}}
                </div>
            `).join('') || '<div class="empty-state">No tasks yet</div>';
        }}
        async function loadMemory() {{
            const memory = await fetchJSON('/api/memory');
            document.getElementById('memory-content').innerHTML = memory.map(m => `
                <div class="entry">
                    <div class="entry-header">
                        <span class="badge badge-${{m.type}}">${{m.type}}</span>
                        <span class="entry-title">${{m.title}}</span>
                        <span class="entry-meta">${{new Date(m.timestamp).toLocaleString()}}</span>
                    </div>
                    <div class="entry-content">${{m.content}}</div>
                    <div class="entry-tags">${{m.tags.map(tag => `<span class="tag">${{tag}}</span>`).join('')}}</div>
                </div>
            `).join('') || '<div class="empty-state">No memory entries yet</div>';
        }}
        async function loadAlerts() {{
            const alerts = await fetchJSON('/api/alerts');
            document.getElementById('alerts-content').innerHTML = alerts.map(a => `
                <div class="alert-item alert-${{a.level}}">
                    <div class="alert-header">
                        <span class="alert-title">${{a.title}}</span>
                        <span class="alert-time">${{new Date(a.timestamp).toLocaleString()}}</span>
                    </div>
                    <div class="alert-message">${{a.message}}</div>
                    ${{!a.acknowledged ? '<button class="btn-ack" onclick="acknowledgeAlert(\\'' + a.id + '\\')">Acknowledge</button>' : '<span style="color:#4ec9b0;font-size:0.75rem;">✓ Acknowledged</span>'}}
                </div>
            `).join('') || '<div class="empty-state">No alerts</div>';
        }}
        async function acknowledgeAlert(id) {{
            await fetch('/api/acknowledge/' + id, {{method: 'GET'}});
            loadAlerts();
            loadQuickStats();
        }}
        async function loadSessions() {{
            const sessions = await fetchJSON('/api/sessions');
            document.getElementById('sessions-content').innerHTML = sessions.map(s => `
                <div class="entry">
                    <div class="entry-header">
                        <span class="badge badge-note">Session</span>
                        <span class="entry-title">${{s.id}}</span>
                        <span class="entry-meta">Started: ${{new Date(s.start_time).toLocaleString()}}</span>
                    </div>
                    <div class="entry-content">${{s.summary || 'No summary'}}</div>
                </div>
            `).join('') || '<div class="empty-state">No sessions</div>';
        }}
        // Initial load
        loadPanel('dashboard');
        // Auto-refresh every 10 seconds
        setInterval(() => loadPanel(currentPanel), 10000);
    </script>
</body>
</html>"""

    # ============================================
    # MEMORY ENTRY METHODS
    # ============================================
    def add_memory(self, type: str, title: str, content: str, tags: List[str] = None, project: str = "default", status: str = "completed", metadata: Dict = None) -> str:
        """Add a memory entry"""
        # Use UUID for guaranteed uniqueness
        entry_id = f"mem_{uuid.uuid4().hex[:16]}"
        tags = tags or []
        metadata = metadata or {}

        entry = MemoryEntry(
            id=entry_id,
            timestamp=datetime.now().isoformat(),
            session_id=self.session_id,
            type=type,
            title=title,
            content=content,
            tags=tags,
            project=project,
            status=status,
            metadata=metadata
        )

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO memory_entries (id, timestamp, session_id, type, title, content, tags, project, status, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (entry.id, entry.timestamp, entry.session_id, entry.type, entry.title, entry.content,
              json.dumps(entry.tags), entry.project, entry.status, json.dumps(entry.metadata)))
        conn.commit()
        conn.close()

        # Sync to cloud
        self._sync_to_cloud(entry)

        return entry_id

    def get_all_memory(self) -> List[Dict]:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM memory_entries ORDER BY timestamp DESC")
        rows = cursor.fetchall()
        conn.close()

        return [{
            "id": r[0], "timestamp": r[1], "session_id": r[2], "type": r[3],
            "title": r[4], "content": r[5], "tags": json.loads(r[6]),
            "project": r[7], "status": r[8], "metadata": json.loads(r[9])
        } for r in rows]

    # ============================================
    # TASK METHODS
    # ============================================
    def add_task(self, title: str, description: str, priority: int = 2, tags: List[str] = None, project: str = "default", dependencies: List[str] = None) -> str:
        """Add a task"""
        task_id = f"task_{uuid.uuid4().hex[:16]}"
        tags = tags or []
        dependencies = dependencies or []

        task = Task(
            id=task_id,
            timestamp=datetime.now().isoformat(),
            session_id=self.session_id,
            title=title,
            description=description,
            status="pending",
            priority=priority,
            tags=tags,
            project=project,
            dependencies=dependencies
        )

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO tasks (id, timestamp, session_id, title, description, status, priority, tags, project, dependencies, result, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (task.id, task.timestamp, task.session_id, task.title, task.description, task.status,
              task.priority, json.dumps(task.tags), task.project, json.dumps(task.dependencies), None, None))
        conn.commit()
        conn.close()

        # Also add as memory entry for tracking
        self.add_memory("task", title, description, tags + ["task"], project, "pending", {"task_id": task_id, "priority": priority})

        return task_id

    def update_task(self, task_id: str, status: str = None, result: str = None, error: str = None):
        """Update task status/result/error"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        updates = []
        params = []
        if status:
            updates.append("status = ?")
            params.append(status)
        if result is not None:
            updates.append("result = ?")
            params.append(result)
        if error is not None:
            updates.append("error = ?")
            params.append(error)

        if updates:
            params.append(task_id)
            cursor.execute(f"UPDATE tasks SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()

        conn.close()

        # Update corresponding memory entry
        if status:
            self.add_memory("task", f"Task updated: {task_id}", f"Status changed to {status}", ["task", "update"], "default", status, {"task_id": task_id})

    def get_all_tasks(self) -> List[Dict]:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM tasks ORDER BY timestamp DESC")
        rows = cursor.fetchall()
        conn.close()

        return [{
            "id": r[0], "timestamp": r[1], "session_id": r[2], "title": r[3],
            "description": r[4], "status": r[5], "priority": r[6],
            "tags": json.loads(r[7]), "project": r[8], "dependencies": json.loads(r[9]),
            "result": r[10], "error": r[11]
        } for r in rows]

    # ============================================
    # ALERT METHODS
    # ============================================
    def alert(self, title: str, message: str, level: LogLevel = LogLevel.ALERT):
        """Create an alert/warning/error"""
        alert_id = f"alert_{uuid.uuid4().hex[:16]}"

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO alerts (id, timestamp, session_id, level, title, message, acknowledged)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (alert_id, datetime.now().isoformat(), self.session_id, level.value, title, message, False))
        conn.commit()
        conn.close()

        # Also log to console
        prefix = {"info": "ℹ️", "warning": "⚠️", "error": "❌", "alert": "🚨", "success": "✅"}.get(level.value, "📢")
        print(f"{prefix} [{level.value.upper()}] {title}: {message}")

        # Add to memory for persistence
        self.add_memory(level.value, title, message, [level.value, "alert"], "default", "acknowledged" if level == LogLevel.INFO else "pending")

    def get_all_alerts(self) -> List[Dict]:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM alerts ORDER BY timestamp DESC")
        rows = cursor.fetchall()
        conn.close()

        return [{
            "id": r[0], "timestamp": r[1], "session_id": r[2], "level": r[3],
            "title": r[4], "message": r[5], "acknowledged": bool(r[6])
        } for r in rows]

    def acknowledge_alert(self, alert_id: str):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("UPDATE alerts SET acknowledged = TRUE WHERE id = ?", (alert_id,))
        conn.commit()
        conn.close()

    # ============================================
    # SESSION METHODS
    # ============================================
    def get_all_sessions(self) -> List[Dict]:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM sessions ORDER BY start_time DESC")
        rows = cursor.fetchall()
        conn.close()

        return [{
            "id": r[0], "start_time": r[1], "end_time": r[2],
            "project": r[3], "summary": r[4]
        } for r in rows]

    def end_session(self, summary: str = ""):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("UPDATE sessions SET end_time = ?, summary = ? WHERE id = ?",
                       (datetime.now().isoformat(), summary, self.session_id))
        conn.commit()
        conn.close()

    # ============================================
    # STATS
    # ============================================
    def get_stats(self) -> Dict:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*) FROM memory_entries")
        memory_entries = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM tasks")
        tasks_total = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = 'completed'")
        tasks_completed = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = 'in_progress'")
        tasks_in_progress = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM alerts WHERE acknowledged = FALSE")
        alerts_unack = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM sessions")
        sessions = cursor.fetchone()[0]

        conn.close()

        return {
            "memory_entries": memory_entries,
            "tasks_total": tasks_total,
            "tasks_completed": tasks_completed,
            "tasks_in_progress": tasks_in_progress,
            "alerts_unack": alerts_unack,
            "sessions": sessions
        }

    # ============================================
    # CLOUD SYNC
    # ============================================
    def _sync_to_cloud(self, entry: MemoryEntry):
        """Sync memory entry to cloud storage (Google Drive via rclone)"""
        try:
            # Write to local cloud dir
            cloud_file = self.cloud_dir / "memory" / f"{entry.id}.json"
            cloud_file.parent.mkdir(parents=True, exist_ok=True)
            cloud_file.write_text(json.dumps(asdict(entry), indent=2))

            # Try rclone sync to Google Drive
            subprocess.run(["rclone", "copy", str(self.cloud_dir), "gdrive:nemotron-memory"],
                         capture_output=True, timeout=30)
        except Exception:
            pass  # Silent fail for cloud sync

    def sync_all_to_cloud(self):
        """Sync all memory to cloud"""
        try:
            subprocess.run(["rclone", "sync", str(self.cloud_dir), "gdrive:nemotron-memory", "--progress"],
                         capture_output=True, timeout=120)
            self.alert("Cloud Sync", "Memory synced to Google Drive", LogLevel.SUCCESS)
        except Exception as e:
            self.alert("Cloud Sync Failed", str(e), LogLevel.ERROR)


# Global instance
# Global memory instance (lazy initialization)
_memory_instance = None

def get_memory() -> MemorySystem:
    global _memory_instance
    if _memory_instance is None:
        _memory_instance = MemorySystem()
    return _memory_instance

# Convenience functions
def log_info(title: str, message: str):
    get_memory().alert(title, message, LogLevel.INFO)

def log_warning(title: str, message: str):
    get_memory().alert(title, message, LogLevel.WARNING)

def log_error(title: str, message: str):
    get_memory().alert(title, message, LogLevel.ERROR)

def log_alert(title: str, message: str):
    get_memory().alert(title, message, LogLevel.ALERT)

def log_success(title: str, message: str):
    get_memory().alert(title, message, LogLevel.SUCCESS)

def add_task(title: str, description: str, **kwargs):
    return get_memory().add_task(title, description, **kwargs)

def update_task(task_id: str, **kwargs):
    get_memory().update_task(task_id, **kwargs)

def add_memory(type: str, title: str, content: str, **kwargs):
    return get_memory().add_memory(type, title, content, **kwargs)


if __name__ == "__main__":
    # Demo
    m = get_memory()
    print("Memory System initialized")
    print(f"Web UI: http://127.0.0.1:{m.web_server_port}")
    print(f"Session: {m.session_id}")

    # Add some test data
    m.add_task("Setup repository", "Create nemotron-claude-anywhere repo with all 4 files", priority=1, tags=["setup", "repo"])
    m.add_task("Test proxy", "Verify both models respond with 200 OK", priority=1, tags=["test", "proxy"])
    m.add_task("Push to GitHub", "Push repository as public repo", priority=2, tags=["deploy", "github"])

    m.add_memory("note", "Repository created", "Created nemotron-claude-anywhere with requirements.txt, install.sh, proxy.py, .gitignore", tags=["setup"])
    m.add_memory("output", "Proxy test", "Both nemotron-3-ultra and nemotron-3-nano respond correctly", tags=["test"])

    log_success("System Ready", "All components initialized successfully")
    log_warning("API Key", "NVIDIA_API_KEY needs to be set in ~/.env")
    log_info("Web UI", f"Memory dashboard available at http://127.0.0.1:{m.web_server_port}")

    # Keep running
    try:
        while True:
            time.sleep(60)
            m.sync_all_to_cloud()
    except KeyboardInterrupt:
        m.end_session("Demo session completed")
        print("\nMemory system stopped")