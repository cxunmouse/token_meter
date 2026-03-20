#!/usr/bin/env python3
"""
Token Meter - HTTP 代理服务器，用于转发聊天完成请求到多个 AI 模型后端
"""

import json
import http.client
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from itertools import cycle
from datetime import datetime
import os
import socket

# ANSI 颜色代码
COLOR_GREEN = "\033[92m"
COLOR_YELLOW = "\033[93m"
COLOR_RED = "\033[91m"
COLOR_PURPLE = "\033[95m"
COLOR_RESET = "\033[0m"

# 全局变量
CONFIG_FILE = "config.json"
LOG_FILE = "interaction_log.jsonl"
STATS_DIR = "stats"
MODEL_STATE_FILE = "model_state.json"
MODE_STATE_FILE = "mode_state.json"
config = None
model_cycle = None
model_enabled_states = {}  # 存储模型启用状态：{model_name: True/False}
current_mode = "round"  # 当前模式："round"(轮流) 或 "priority"(专一)


def get_stats_filename():
    """获取当天的统计文件名"""
    date_str = datetime.now().strftime("%Y-%m-%d")
    return os.path.join(STATS_DIR, f"stats_{date_str}.json")


def update_model_stats(model_name):
    """更新模型调用次数统计"""
    try:
        os.makedirs(STATS_DIR, exist_ok=True)
        stats_file = get_stats_filename()
        
        stats = {}
        if os.path.exists(stats_file):
            with open(stats_file, "r", encoding="utf-8") as f:
                stats = json.load(f)
        
        if model_name not in stats:
            stats[model_name] = 0
        stats[model_name] += 1
        
        with open(stats_file, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"更新统计失败：{e}")


def load_config():
    """加载配置文件"""
    global config, model_cycle
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = json.load(f)

    # 创建模型轮询器
    models = config.get("models", [])
    if models:
        model_cycle = cycle(range(len(models)))

    # 加载模型启用状态
    load_model_states()
    
    # 加载模式状态
    load_mode_state()


def load_model_states():
    """加载模型启用状态"""
    global model_enabled_states
    if os.path.exists(MODEL_STATE_FILE):
        try:
            with open(MODEL_STATE_FILE, "r", encoding="utf-8") as f:
                model_enabled_states = json.load(f)
        except:
            model_enabled_states = {}
    
    # 确保所有模型都有默认状态（启用）
    models = config.get("models", []) if config else []
    for model in models:
        model_name = model.get("name", "unknown")
        if model_name not in model_enabled_states:
            model_enabled_states[model_name] = True


def save_model_states():
    """保存模型启用状态"""
    global model_enabled_states
    try:
        with open(MODEL_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(model_enabled_states, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存模型状态失败：{e}")


def set_model_enabled(model_name, enabled):
    """设置模型的启用状态"""
    global model_enabled_states
    model_enabled_states[model_name] = enabled
    save_model_states()


def get_model_enabled(model_name):
    """获取模型的启用状态"""
    return model_enabled_states.get(model_name, True)


def load_mode_state():
    """加载模式状态"""
    global current_mode
    if os.path.exists(MODE_STATE_FILE):
        try:
            with open(MODE_STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
                current_mode = state.get("mode", "round")
        except:
            current_mode = "round"


def save_mode_state():
    """保存模式状态"""
    global current_mode
    try:
        with open(MODE_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"mode": current_mode}, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存模式状态失败：{e}")


def set_mode(mode):
    """设置当前模式"""
    global current_mode
    if mode in ["round", "priority"]:
        current_mode = mode
        save_mode_state()


def get_mode():
    """获取当前模式"""
    return current_mode


def get_model_daily_usage(model_name):
    """获取模型当天的调用次数"""
    stats_file = get_stats_filename()
    if not os.path.exists(stats_file):
        return 0
    try:
        with open(stats_file, "r", encoding="utf-8") as f:
            stats = json.load(f)
        return stats.get(model_name, 0)
    except:
        return 0


def get_next_model():
    """获取下一个可用的模型配置（跳过未启用和达到调用上限的模型）"""
    global model_cycle, current_mode
    if model_cycle is None:
        return None

    models = config.get("models", [])
    if not models:
        return None

    # 获取所有可用的模型（启用且未达上限）
    available_models = []
    for index, model in enumerate(models):
        model_name = model.get("name", "unknown")

        # 检查模型是否启用
        if not get_model_enabled(model_name):
            continue

        # 检查是否设置了调用上限
        limit_count = model.get("limit_count")
        current_usage = 0
        if limit_count is not None:
            current_usage = get_model_daily_usage(model_name)
            if current_usage >= limit_count:
                print(f"{COLOR_RED}模型 {model_name} 今日调用次数已达上限 ({current_usage}/{limit_count})，跳过{COLOR_RESET}")
                continue

        available_models.append((index, model, current_usage))

    if not available_models:
        print(f"{COLOR_RED}所有模型今日调用次数均已达上限或全部未启用{COLOR_RESET}")
        return None

    # 根据模式选择模型
    if current_mode == "priority":
        # 专一模式：选择 score 最高的模型
        best_model = None
        best_score = -1
        for index, model, current_usage in available_models:
            score = model.get("score", 0)
            if score > best_score:
                best_score = score
                best_model = (index, model, current_usage)
        
        if best_model:
            index, model, current_usage = best_model
            limit_count = model.get("limit_count")
            print(f"使用模型 {index}：{model.get('name', 'unknown')} (score={best_score}, {current_usage}/{limit_count if limit_count else '∞'}){COLOR_RESET}")
            return model
    else:
        # 轮流模式：使用轮询器选择
        tried_count = 0
        while tried_count < len(models):
            index = next(model_cycle)
            model = models[index]
            model_name = model.get("name", "unknown")

            # 检查模型是否启用
            if not get_model_enabled(model_name):
                # print(f"{COLOR_YELLOW}模型 {model_name} 未启用，跳过{COLOR_RESET}")
                tried_count += 1
                continue

            # 检查是否设置了调用上限
            limit_count = model.get("limit_count")
            current_usage = 0
            if limit_count is not None:
                current_usage = get_model_daily_usage(model_name)
                if current_usage >= limit_count:
                    print(f"{COLOR_RED}模型 {model_name} 今日调用次数已达上限 ({current_usage}/{limit_count})，跳过{COLOR_RESET}")
                    tried_count += 1
                    continue

            print(f"使用模型 {index}：{model_name} ({current_usage}/{limit_count if limit_count else '∞'}){COLOR_RESET}")
            return model

    # 所有模型都达到上限或未启用
    print(f"{COLOR_RED}所有模型今日调用次数均已达上限或全部未启用{COLOR_RESET}")
    return None


def log_interaction(request_data, response_data, model_config, status_code):
    """记录与模型的交互信息"""
    log_entry = {
        "timestamp": datetime.now().isoformat(),
        "model_name": model_config.get("name", "unknown"),
        "model": model_config.get("model", "unknown"),
        "model_url": model_config.get("url", "unknown"),
        "request": request_data,
        "response": response_data,
        "status_code": status_code
    }
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"写入日志失败：{e}")
    
    # 调用成功时更新统计
    if status_code == 200:
        update_model_stats(model_config.get("name", "unknown"))


class TokenMeterHandler(BaseHTTPRequestHandler):
    """HTTP 请求处理器"""

    def log_message(self, format, *args):
        """自定义日志格式"""
        print(f"[{self.log_date_time_string()}] {format % args}")

    def log_request(self, code='-', size='-'):
        """自定义请求日志，覆盖默认行为"""
        if self.path == "/admin/status":
            return  # 忽略状态查询 API 请求
        print(f"[{self.log_date_time_string()}] {self.command} {self.path} {code}")

    def send_error_response(self, code, message):
        """发送错误响应"""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        response = json.dumps({"error": message}, ensure_ascii=False)
        self.wfile.write(response.encode("utf-8"))

    def verify_auth(self):
        """验证 Authorization 头"""
        auth_header = self.headers.get("Authorization", "")
        
        if not auth_header:
            return False, "missing"
        
        # 提取 Bearer token
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
        else:
            token = auth_header
        
        # 检查 token 是否在授权列表中
        auth_keys = config.get("auth_keys", [])
        if token in auth_keys:
            return True, None
        
        return False, "invalid"

    def do_POST(self):
        """处理 POST 请求"""
        # 处理管理 API 请求
        if self.path == "/admin/models":
            self.handle_admin_models()
            return
        elif self.path.startswith("/admin/model/"):
            self.handle_admin_model_toggle()
            return
        elif self.path == "/admin/mode":
            self.handle_admin_mode()
            return

        self.handle_meter_request("POST")

    def do_GET(self):
        """处理 GET 请求"""
        # 处理管理界面请求
        if self.path == "/admin" or self.path == "/admin/":
            self.handle_admin_page()
            return
        elif self.path == "/admin/status":
            self.handle_admin_status()
            return
        
        self.handle_meter_request("GET")

    def handle_admin_page(self):
        """处理管理页面请求"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.end_headers()
        
        html = self.generate_admin_html()
        self.wfile.write(html.encode("utf-8"))
    
    def handle_admin_status(self):
        """处理状态查询 API"""
        models = config.get("models", []) if config else []
        status_data = []

        for model in models:
            model_name = model.get("name", "unknown")
            enabled = get_model_enabled(model_name)
            usage = get_model_daily_usage(model_name)
            limit = model.get("limit_count")
            score = model.get("score", 0)

            status_data.append({
                "name": model_name,
                "model": model.get("model", ""),
                "url": model.get("url", ""),
                "enabled": enabled,
                "usage": usage,
                "limit": limit,
                "score": score
            })

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"models": status_data, "mode": get_mode()}, ensure_ascii=False).encode("utf-8"))
    
    def handle_admin_models(self):
        """处理模型状态更新 API"""
        if self.command != "POST":
            self.send_error_response(405, "Method Not Allowed")
            return
        
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)
        
        try:
            data = json.loads(body.decode("utf-8"))
            model_name = data.get("name")
            enabled = data.get("enabled")
            
            if model_name is None or enabled is None:
                self.send_error_response(400, "Missing name or enabled field")
                return
            
            set_model_enabled(model_name, enabled)
            
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"success": True}, ensure_ascii=False).encode("utf-8"))
        except json.JSONDecodeError:
            self.send_error_response(400, "Invalid JSON")
    
    def handle_admin_model_toggle(self):
        """处理单个模型切换 API"""
        if self.command != "POST":
            self.send_error_response(405, "Method Not Allowed")
            return
        
        # 从路径中提取模型名称
        parts = self.path.split("/")
        if len(parts) < 4:
            self.send_error_response(400, "Invalid path")
            return
        
        model_name = urllib.parse.unquote(parts[3])
        
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length) if content_length > 0 else b"{}"
        
        try:
            data = json.loads(body.decode("utf-8"))
            enabled = data.get("enabled", True)
            
            set_model_enabled(model_name, enabled)
            
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"success": True}, ensure_ascii=False).encode("utf-8"))
        except json.JSONDecodeError:
            self.send_error_response(400, "Invalid JSON")

    def handle_admin_mode(self):
        """处理模式设置 API"""
        if self.command != "POST":
            self.send_error_response(405, "Method Not Allowed")
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        try:
            data = json.loads(body.decode("utf-8"))
            mode = data.get("mode")

            if mode not in ["round", "priority"]:
                self.send_error_response(400, "Invalid mode. Must be 'round' or 'priority'")
                return

            set_mode(mode)

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"success": True, "mode": mode}, ensure_ascii=False).encode("utf-8"))
        except json.JSONDecodeError:
            self.send_error_response(400, "Invalid JSON")

    def generate_admin_html(self):
        """生成管理页面 HTML"""
        return '''<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Token Meter 管理后台</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
        }
        .container {
            max-width: 900px;
            margin: 0 auto;
            background: white;
            border-radius: 16px;
            box-shadow: 0 20px 60px rgba(0,0,0,0.3);
            overflow: hidden;
        }
        .header {
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 30px;
            text-align: center;
        }
        .header h1 { font-size: 28px; margin-bottom: 8px; }
        .header p { opacity: 0.9; font-size: 14px; }
        .content { padding: 30px; }
        .model-list { list-style: none; }
        .model-item {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 20px;
            border: 2px solid #e8ecef;
            border-radius: 12px;
            margin-bottom: 15px;
            transition: all 0.3s ease;
        }
        .model-item:hover {
            border-color: #667eea;
            box-shadow: 0 4px 15px rgba(102, 126, 234, 0.15);
        }
        .model-info { flex: 1; }
        .model-name {
            font-size: 18px;
            font-weight: 600;
            color: #333;
            margin-bottom: 8px;
        }
        .model-details {
            font-size: 13px;
            color: #666;
        }
        .model-details span {
            margin-right: 15px;
        }
        .usage-badge {
            display: inline-block;
            padding: 4px 12px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: 500;
        }
        .usage-normal {
            background: #e8f5e9;
            color: #2e7d32;
        }
        .usage-warning {
            background: #fff3e0;
            color: #ef6c00;
        }
        .usage-danger {
            background: #ffebee;
            color: #c62828;
        }
        .toggle-switch {
            position: relative;
            width: 60px;
            height: 32px;
            margin-left: 20px;
        }
        .toggle-switch input {
            opacity: 0;
            width: 0;
            height: 0;
        }
        .toggle-slider {
            position: absolute;
            cursor: pointer;
            top: 0;
            left: 0;
            right: 0;
            bottom: 0;
            background-color: #ccc;
            transition: 0.3s;
            border-radius: 32px;
        }
        .toggle-slider:before {
            position: absolute;
            content: "";
            height: 24px;
            width: 24px;
            left: 4px;
            bottom: 4px;
            background-color: white;
            transition: 0.3s;
            border-radius: 50%;
        }
        input:checked + .toggle-slider {
            background-color: #667eea;
        }
        input:checked + .toggle-slider:before {
            transform: translateX(28px);
        }
        .refresh-btn {
            display: block;
            margin: 20px auto 0;
            padding: 12px 30px;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            border: none;
            border-radius: 8px;
            font-size: 16px;
            cursor: pointer;
            transition: transform 0.2s;
        }
        .refresh-btn:hover {
            transform: scale(1.05);
        }
        .last-update {
            text-align: center;
            margin-top: 15px;
            font-size: 13px;
            color: #999;
        }
        .status-indicator {
            display: inline-block;
            width: 10px;
            height: 10px;
            border-radius: 50%;
            margin-right: 8px;
        }
        .status-enabled { background: #4caf50; }
        .status-disabled { background: #9e9e9e; }
        .mode-section {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 15px;
            margin-bottom: 25px;
            padding: 20px;
            background: #f8f9fa;
            border-radius: 12px;
        }
        .mode-label {
            font-size: 16px;
            font-weight: 600;
            color: #333;
        }
        .mode-select {
            padding: 12px 20px;
            font-size: 14px;
            border: 2px solid #667eea;
            border-radius: 8px;
            background: white;
            color: #333;
            cursor: pointer;
            outline: none;
            min-width: 280px;
            font-family: inherit;
            line-height: 1.5;
        }
        .mode-select option {
            padding: 10px;
            line-height: 1.6;
        }
        .mode-select:hover {
            border-color: #764ba2;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>🚀 Token Meter 管理后台</h1>
            <p>实时管理模型启用状态和调用统计</p>
        </div>
        <div class="content">
            <div class="mode-section">
                <span class="mode-label">📌 模式：</span>
                <select class="mode-select" id="modeSelect" onchange="changeMode()">
                    <option value="round">🔄 轮流模式 - 所有启用的模型按顺序轮流使用，均匀分配请求</option>
                    <option value="priority">⭐ 专一模式 - 始终使用 score 权重最高的启用模型，优先保障高质量</option>
                </select>
            </div>
            <ul class="model-list" id="modelList">
                <li style="text-align: center; padding: 40px; color: #999;">加载中...</li>
            </ul>
            <button class="refresh-btn" onclick="loadModels()">🔄 刷新数据</button>
            <p class="last-update" id="lastUpdate"></p>
        </div>
    </div>

    <script>
        function loadModels() {
            fetch("/admin/status")
                .then(res => res.json())
                .then(data => {
                    renderModels(data.models);
                    updateModeSelect(data.mode);
                    updateLastRefresh();
                })
                .catch(err => {
                    document.getElementById("modelList").innerHTML =
                        \'<li style="text-align: center; padding: 40px; color: #c62828;">加载失败：\' + err + \'</li>\';
                });
        }

        function updateModeSelect(mode) {
            const select = document.getElementById("modeSelect");
            select.value = mode;
        }

        function changeMode() {
            const select = document.getElementById("modeSelect");
            const mode = select.value;

            fetch("/admin/mode", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ mode: mode })
            })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    // 模式切换成功，无需额外操作，下拉列表已自动保持选中状态
                } else {
                    alert("更新失败");
                    loadModels();
                }
            })
            .catch(err => {
                alert("更新失败：" + err);
                loadModels();
            });
        }

        function renderModels(models) {
            const list = document.getElementById("modelList");
            if (models.length === 0) {
                list.innerHTML = \'<li style="text-align: center; padding: 40px; color: #999;">暂无模型配置</li>\';
                return;
            }

            list.innerHTML = models.map(model => {
                const usagePercent = model.limit ? (model.usage / model.limit * 100) : 0;
                let usageClass = "usage-normal";
                if (model.limit && usagePercent >= 80) usageClass = "usage-danger";
                else if (model.limit && usagePercent >= 50) usageClass = "usage-warning";

                const usageText = model.limit ? `${model.usage}/${model.limit}` : `${model.usage}`;

                return `
                <li class="model-item">
                    <div class="model-info">
                        <div class="model-name">
                            <span class="status-indicator ${model.enabled ? "status-enabled" : "status-disabled"}"></span>
                            ${escapeHtml(model.name)}
                        </div>
                        <div class="model-details">
                            <span>📦 ${escapeHtml(model.model)}</span>
                            <span>🔗 ${escapeUrl(model.url)}</span>
                            <span>⭐ 权重：${model.score || 0}</span>
                            <span class="usage-badge ${usageClass}">📊 调用：${usageText}</span>
                        </div>
                    </div>
                    <label class="toggle-switch">
                        <input type="checkbox" ${model.enabled ? "checked" : ""}
                               onchange="toggleModel(\'${escapeHtml(model.name)}\', this.checked)">
                        <span class="toggle-slider"></span>
                    </label>
                </li>
                `;
            }).join("");
        }

        function toggleModel(name, enabled) {
            fetch("/admin/models", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ name: name, enabled: enabled })
            })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    loadModels();
                } else {
                    alert("更新失败");
                    loadModels();
                }
            })
            .catch(err => {
                alert("更新失败：" + err);
                loadModels();
            });
        }
        
        function updateLastRefresh() {
            const now = new Date();
            document.getElementById("lastUpdate").textContent = 
                "最后更新：" + now.toLocaleTimeString("zh-CN");
        }
        
        function escapeHtml(text) {
            const div = document.createElement("div");
            div.textContent = text;
            return div.innerHTML;
        }
        
        function escapeUrl(url) {
            try {
                const parsed = new URL(url);
                return parsed.hostname + (parsed.pathname.length > 1 ? parsed.pathname : "");
            } catch {
                return url;
            }
        }
        
        // 自动刷新
        setInterval(loadModels, 3000);
        
        // 页面加载时获取数据
        loadModels();
    </script>
</body>
</html>'''

    def handle_meter_request(self, method):
        """处理代理请求，透传到后端"""
        # 检查路径，必须以 /v1 开头
        if not self.path.startswith("/v1"):
            self.send_error_response(404, "Not Found")
            return

        # 健康检查
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')
            return

        # 验证 Authorization
        auth_valid, auth_error = self.verify_auth()

        if not auth_valid:
            if auth_error == "missing":
                self.send_error_response(401, "Unauthorized")
            else:
                self.send_error_response(403, "Forbidden")
            return

        # 读取请求体（如果有）
        body = None
        client_request = None
        stream_mode = False
        if method == "POST":
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length)

            try:
                client_request = json.loads(body.decode("utf-8"))
                # 检查是否为流式请求
                stream_mode = client_request.get("stream", False)
            except json.JSONDecodeError:
                self.send_error_response(400, "Invalid JSON")
                return

        # 构建转发请求（仅 POST 且需要修改 body 的情况）
        forward_request = None
        request_body = body
        if method == "POST" and client_request:
            # 保留用户原始请求，仅修改 model 字段
            forward_request = client_request.copy()
            request_body = None  # 将在循环中根据模型重新构建

        # 尝试多个模型直到成功
        last_error = None
        retry_count = 0
        while True:
            print(f"{COLOR_PURPLE}[访问开始] 请求：{self.command} {self.path}, stream={stream_mode}, 重试次数：{retry_count}{COLOR_RESET}")

            # 获取下一个可用的模型
            model_config = get_next_model()
            if not model_config:
                if last_error:
                    self.send_error_response(502, f"All models failed: {last_error}")
                else:
                    self.send_error_response(503, "No models configured")
                print(f"{COLOR_RED}[访问结束] 请求：{self.command} {self.path}, 结果：无可用模型{COLOR_RESET}")
                return

            # 更新请求体中的 model 字段
            if forward_request:
                forward_request["model"] = model_config["model"]
                request_body = json.dumps(forward_request, ensure_ascii=False).encode("utf-8")

            # 解析目标 URL
            parsed_url = urllib.parse.urlparse(model_config["url"])
            host = parsed_url.hostname
            port = parsed_url.port or (443 if parsed_url.scheme == "https" else 80)
            base_path = parsed_url.path.rstrip("/")
            # 拼接完整路径：去掉 /v1 前缀，保留查询参数
            path_parts = self.path.split("?")
            backend_path = base_path + path_parts[0][3:]  # 去掉 /v1 前缀
            if len(path_parts) > 1:
                backend_path += "?" + path_parts[1]  # 保留查询参数

            # 创建连接
            if parsed_url.scheme == "https":
                conn = http.client.HTTPSConnection(host, port, timeout=30)
            else:
                conn = http.client.HTTPConnection(host, port, timeout=30)

            try:
                # 构建请求头
                headers = {
                    "Authorization": f"Bearer {model_config['key']}"
                }
                if method == "POST":
                    headers["Content-Type"] = "application/json"

                # 发送请求到后端
                conn.request(
                    method,
                    backend_path,
                    body=request_body if method == "POST" else None,
                    headers=headers
                )

                # 获取响应
                response = conn.getresponse()

                # 如果后端返回成功，处理响应并返回
                if response.status == 200:
                    if stream_mode:
                        # 流式模式：逐块转发响应
                        self.send_response(response.status)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "close")  # 流式结束后关闭连接
                        self.send_header("X-Accel-Buffering", "no")
                        self.end_headers()

                        # 逐块读取并转发
                        try:
                            while True:
                                chunk = response.read(8192)
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                self.wfile.flush()
                        except Exception as stream_err:
                            print(f"流式传输中断：{stream_err}")

                        # 记录日志（简化）
                        log_interaction(
                            forward_request if client_request else {"method": method},
                            {"streamed": True},
                            model_config,
                            response.status
                        )

                        # 流式传输完成后确保数据发送完毕
                        try:
                            self.wfile.flush()
                        except:
                            pass
                    else:
                        # 非流式模式：一次性读取完整响应
                        response_body = response.read()

                        # 解析响应数据用于日志
                        response_data = None
                        try:
                            response_data = json.loads(response_body.decode("utf-8"))
                        except:
                            response_data = {"raw": response_body.decode("utf-8", errors="ignore")}

                        # 记录交互信息
                        log_data = forward_request if method == "POST" and client_request else {"method": method}
                        log_interaction(log_data, response_data, model_config, response.status)

                        # 返回响应给客户端
                        self.send_response(response.status)

                        # 复制响应头
                        for header, value in response.getheaders():
                            if header.lower() not in ["transfer-encoding", "connection"]:
                                self.send_header(header, value)

                        self.end_headers()
                        self.wfile.write(response_body)

                    conn.close()
                    print(f"{COLOR_GREEN}[访问结束] 请求：{self.command} {self.path}, 结果：成功，模型：{model_config['name']}{COLOR_RESET}")
                    return  # 成功返回
                else:
                    # 后端返回错误，记录并尝试下一个模型
                    last_error = f"Model {model_config['name']} returned {response.status}"
                    response_body = response.read().decode('utf-8', errors='ignore')
                    print(f"{COLOR_RED}模型 {model_config['name']} 返回错误：{response.status}{response_body}{COLOR_RESET}")
                    conn.close()
                    retry_count += 1
                    continue

            except Exception as e:
                # 连接或请求失败，尝试下一个模型
                last_error = str(e)
                print(f"{COLOR_RED}模型 {model_config['name']} 请求失败：{e}{COLOR_RESET}")
                conn.close()
                retry_count += 1
                continue


def main():
    """主函数"""
    # 加载配置
    try:
        load_config()
    except FileNotFoundError:
        print(f"错误：配置文件 {CONFIG_FILE} 不存在")
        return
    except json.JSONDecodeError:
        print(f"错误：配置文件 {CONFIG_FILE} 格式不正确")
        return
    
    # 获取监听端口
    port = config.get("listen_port", 9999)
    
    # 创建服务器
    server = HTTPServer(("", port), TokenMeterHandler)
    
    hostname = socket.gethostname()
    ip_list = socket.gethostbyname_ex(hostname)
    ip = ip_list[2][0]
    
    print(f"Token Meter 启动成功")
    print("===== 使用配置 =====")
    print("在其他工具中配置以下信息以使用本服务：")
    print(f"  - url: http://{ip}:{port}/v1")
    print(f"  - key: {config.get('auth_keys', [''])[0] if config.get('auth_keys') else '无'}")
    print(f"  - model: all")
    print("")
    print("===== 管理页面 =====")
    print(f"浏览器访问：http://{ip}:{port}/admin")
    print("")
    print("按 Ctrl+C 停止服务")
    
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭服务器...")
        server.shutdown()


if __name__ == "__main__":
    main()


'''
curl http://192.168.1.18:9999/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Accept: text/event-stream" \
  -H "Authorization: Bearer ccnto-asdf" \
  -d '{
  "model": "all-in-one",
  "messages": [
    {
      "role": "user",
      "content": "你好"
    }
  ],
  "stream": true,
  "reasoning": {
    "enabled": false
  }
}' \
--no-buffer
'''