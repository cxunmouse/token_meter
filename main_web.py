#!/usr/bin/env python3
"""
Token Meter - HTTP 代理服务器，用于转发聊天完成请求到多个 AI 模型后端
"""

import json
import http.client
import socket
import urllib.parse
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from itertools import cycle
import os
import time

COLOR_GREEN = "\033[92m"
COLOR_YELLOW = "\033[93m"
COLOR_RED = "\033[91m"
COLOR_PURPLE = "\033[95m"
COLOR_RESET = "\033[0m"

CONFIG_FILE = "config.json"
LOG_FILE = "interaction_log.jsonl"
STATS_DIR = "stats"


class ConfigManager:
    """配置管理器"""

    def __init__(self):
        self.config = None
        self.model_cycle = None
        self._load_config()

    def _load_config(self):
        """加载配置文件"""
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            self.config = json.load(f)
        models = self.config.get("models", [])
        if models:
            self.model_cycle = cycle(range(len(models)))

    def save_config(self):
        """保存配置到文件"""
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"保存配置失败：{e}")

    def get_mode(self):
        """获取当前模式"""
        return self.config.get("mode", "round")

    def set_mode(self, mode):
        """设置当前模式"""
        if mode in ["round", "priority"]:
            self.config["mode"] = mode
            self.save_config()

    def get_model_enabled(self, model_name):
        """获取模型的启用状态"""
        for model in self.config.get("models", []):
            if model.get("name") == model_name:
                return model.get("switchon", True)
        return True

    def set_model_enabled(self, model_name, enabled):
        """设置模型的启用状态"""
        for model in self.config.get("models", []):
            if model.get("name") == model_name:
                model["switchon"] = enabled
                break
        self.save_config()

    def set_log_enabled(self, enabled):
        """设置日志开关"""
        self.config["log_enabled"] = enabled
        self.save_config()

    def is_log_enabled(self):
        """检查日志是否启用"""
        return self.config.get("log_enabled", True)

    def get_auth_keys(self):
        """获取授权密钥列表"""
        return self.config.get("auth_keys", [])

    def get_models(self):
        """获取模型列表"""
        return self.config.get("models", [])

    def get_listen_port(self):
        """获取监听端口"""
        return self.config.get("listen_port", 9999)

    def get_next_model(self):
        """获取下一个可用的模型配置"""
        if self.model_cycle is None:
            return None

        models = self.config.get("models", [])
        if not models:
            return None

        stats = load_stats()
        available_models = []

        for index, model in enumerate(models):
            model_name = model.get("name", "unknown")
            if not self.get_model_enabled(model_name):
                continue

            current_usage = stats.get(model_name, {"count": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
            limit_count = model.get("limit_count")
            limit_token = model.get("limit_token")

            if limit_count and limit_count > 0 and current_usage.get("count", 0) >= limit_count:
                print(f"{COLOR_RED}模型 {model_name} 今日调用次数已达上限 ({current_usage.get('count', 0)}/{limit_count})，跳过{COLOR_RESET}")
                continue

            if limit_token and limit_token > 0 and current_usage.get("total_tokens", 0) >= limit_token:
                print(f"{COLOR_RED}模型 {model_name} 今日 token 消耗已达上限 ({current_usage.get('total_tokens', 0)}/{limit_token})，跳过{COLOR_RESET}")
                continue

            available_models.append((index, model, current_usage))

        if not available_models:
            print(f"{COLOR_RED}所有模型今日调用次数均已达上限或全部未启用{COLOR_RESET}")
            return None

        if self.get_mode() == "priority":
            best_model = max(available_models, key=lambda x: x[1].get("score", 0))
            index, model, current_usage = best_model
            self._print_model_status(model, current_usage)
            return model
        else:
            tried_count = 0
            while tried_count < len(models):
                index = next(self.model_cycle)
                model = models[index]
                model_name = model.get("name", "unknown")

                if not self.get_model_enabled(model_name):
                    tried_count += 1
                    continue

                limit_count = model.get("limit_count")
                current_usage = stats.get(model_name, {"count": 0}).get("count", 0)
                if limit_count and limit_count > 0 and current_usage >= limit_count:
                    print(f"{COLOR_RED}模型 {model_name} 今日调用次数已达上限 ({current_usage}/{limit_count})，跳过{COLOR_RESET}")
                    tried_count += 1
                    continue

                # print(f"使用模型 {index}：{model_name} ({current_usage}/{limit_count if limit_count else '∞'}){COLOR_RESET}")
                return model

        print(f"{COLOR_RED}所有模型今日调用次数均已达上限或全部未启用{COLOR_RESET}")
        return None

    def _print_model_status(self, model, current_usage):
        """打印模型状态信息"""
        limit_count = model.get("limit_count")
        limit_token = model.get("limit_token")
        count_str = f"{current_usage.get('count', 0)}/{limit_count if limit_count else '∞'}"
        token_str = f"{current_usage.get('total_tokens', 0)}/{limit_token if limit_token else '∞'}"
        print(f"{COLOR_GREEN}使用模型 {model.get('name', 'unknown')} (score={model.get('score', 0)}, count={count_str}, tokens={token_str}){COLOR_RESET}")

    def add_model(self, model_data):
        """添加新模型"""
        required_fields = ["name", "url", "key", "model"]
        for field in required_fields:
            if field not in model_data or not model_data[field]:
                return False, f"Missing required field: {field}"

        for model in self.config.get("models", []):
            if model.get("name") == model_data["name"]:
                return False, f"Model '{model_data['name']}' already exists"

        new_model = {
            "name": model_data["name"],
            "platform": model_data.get("platform", ""),
            "url": model_data["url"],
            "key": model_data["key"],
            "model": model_data["model"],
            "score": model_data.get("score", 80),
            "limit_count": model_data.get("limit_count", 0),
            "limit_token": model_data.get("limit_token", 0),
            "switchon": model_data.get("switchon", True)
        }

        if "models" not in self.config:
            self.config["models"] = []
        self.config["models"].append(new_model)
        self.save_config()
        self._load_config()
        return True, new_model

    def delete_model(self, model_name):
        """删除模型"""
        models = self.config.get("models", [])
        for i, model in enumerate(models):
            if model.get("name") == model_name:
                models.pop(i)
                self.save_config()
                self._load_config()
                return True
        return False

    def update_model(self, original_name, new_data):
        """更新模型配置"""
        models = self.config.get("models", [])
        model_index = -1
        for i, model in enumerate(models):
            if model.get("name") == original_name:
                model_index = i
                break

        if model_index == -1:
            return False

        new_name = new_data.get("name")
        if new_name and new_name != original_name:
            for model in models:
                if model.get("name") == new_name:
                    return False

        models[model_index].update({
            "name": new_name,
            "platform": new_data.get("platform", ""),
            "url": new_data.get("url", models[model_index].get("url")),
            "key": new_data.get("key", models[model_index].get("key")),
            "model": new_data.get("model", models[model_index].get("model")),
            "score": new_data.get("score", 80),
            "limit_count": new_data.get("limit_count", 0),
            "limit_token": new_data.get("limit_token", 0),
            "switchon": new_data.get("switchon", True)
        })

        self.save_config()
        self._load_config()
        return True

    def get_model_config(self, model_name):
        """获取单个模型的完整配置"""
        for model in self.config.get("models", []):
            if model.get("name") == model_name:
                return {
                    "name": model.get("name", ""),
                    "platform": model.get("platform", ""),
                    "url": model.get("url", ""),
                    "key": model.get("key", ""),
                    "model": model.get("model", ""),
                    "score": model.get("score", 80),
                    "limit_count": model.get("limit_count", 0),
                    "limit_token": model.get("limit_token", 0),
                    "switchon": model.get("switchon", True)
                }
        return None


config_manager = None


def get_stats_filename():
    """获取当天的统计文件名"""
    date_str = datetime.now().strftime("%Y-%m-%d")
    return os.path.join(STATS_DIR, f"stats_{date_str}.json")


def load_stats():
    """加载当天的统计数据"""
    stats_file = get_stats_filename()
    stats = {}
    if os.path.exists(stats_file):
        try:
            with open(stats_file, "r", encoding="utf-8") as f:
                stats = json.load(f)
        except:
            pass
    return stats


def save_token_stats(model_name, prompt_tokens, completion_tokens, total_tokens):
    """保存模型 token 消耗统计"""
    try:
        os.makedirs(STATS_DIR, exist_ok=True)
        stats_file = get_stats_filename()

        stats = {}
        if os.path.exists(stats_file):
            with open(stats_file, "r", encoding="utf-8") as f:
                stats = json.load(f)

        if model_name not in stats:
            stats[model_name] = {"count": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

        stats[model_name]["count"] += 1
        stats[model_name]["prompt_tokens"] += prompt_tokens
        stats[model_name]["completion_tokens"] += completion_tokens
        stats[model_name]["total_tokens"] += total_tokens

        with open(stats_file, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存 token 统计失败：{e}")


def log_interaction(request_data, response_data, model_config, status_code, prompt_tokens=0, completion_tokens=0, total_tokens=0):
    """记录与模型的交互信息"""
    if not config_manager.is_log_enabled():
        return

    log_entry = {
        "timestamp": datetime.now().isoformat(),
        "model_name": model_config.get("name", "unknown"),
        "model": model_config.get("model", "unknown"),
        "model_url": model_config.get("url", "unknown"),
        "request": request_data,
        "response": response_data,
        "status_code": status_code,
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens
        }
    }
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"写入日志失败：{e}")


class AdminHandler:
    """管理 API 处理器"""

    def __init__(self, handler):
        self.handler = handler

    def handle_request(self, path, method):
        """路由分发管理请求"""
        routes = {
            "/admin/models": self.handle_models,
            "/admin/model/": self.handle_model_toggle,
            "/admin/mode": self.handle_mode,
            "/admin/log": self.handle_log,
            "/admin/add_model": self.handle_add_model,
            "/admin/delete_model": self.handle_delete_model,
            "/admin/edit_model": self.handle_edit_model,
            "/admin/model_config/": self.handle_model_config,
        }

        for route, handler in routes.items():
            if path == route or path.startswith(route):
                return handler(method)
        return False

    def _read_json_body(self):
        """读取并解析 JSON 请求体"""
        content_length = int(self.handler.headers.get("Content-Length", 0))
        if content_length == 0:
            return {}
        body = self.handler.rfile.read(content_length)
        return json.loads(body.decode("utf-8"))

    def _send_json_response(self, data):
        """发送 JSON 响应"""
        self.handler.send_response(200)
        self.handler.send_header("Content-Type", "application/json")
        self.handler.end_headers()
        try:
            self.handler.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        except (ConnectionAbortedError, BrokenPipeError):
            pass

    def handle_models(self, method):
        """处理模型状态更新"""
        if method != "POST":
            self.handler.send_error_response(405, "Method Not Allowed")
            return True

        try:
            data = self._read_json_body()
            model_name = data.get("name")
            enabled = data.get("enabled")

            if model_name is None or enabled is None:
                self.handler.send_error_response(400, "Missing name or enabled field")
                return True

            config_manager.set_model_enabled(model_name, enabled)
            self._send_json_response({"success": True})
        except json.JSONDecodeError:
            self.handler.send_error_response(400, "Invalid JSON")
        return True

    def handle_model_toggle(self, method):
        """处理单个模型切换"""
        if method != "POST":
            self.handler.send_error_response(405, "Method Not Allowed")
            return True

        parts = self.handler.path.split("/")
        if len(parts) < 4:
            self.handler.send_error_response(400, "Invalid path")
            return True

        model_name = urllib.parse.unquote(parts[3])

        try:
            data = self._read_json_body()
            enabled = data.get("enabled", True)
            config_manager.set_model_enabled(model_name, enabled)
            self._send_json_response({"success": True})
        except json.JSONDecodeError:
            self.handler.send_error_response(400, "Invalid JSON")
        return True

    def handle_mode(self, method):
        """处理模式设置"""
        if method != "POST":
            self.handler.send_error_response(405, "Method Not Allowed")
            return True

        try:
            data = self._read_json_body()
            mode = data.get("mode")

            if mode not in ["round", "priority"]:
                self.handler.send_error_response(400, "Invalid mode. Must be 'round' or 'priority'")
                return True

            config_manager.set_mode(mode)
            self._send_json_response({"success": True, "mode": mode})
        except json.JSONDecodeError:
            self.handler.send_error_response(400, "Invalid JSON")
        return True

    def handle_log(self, method):
        """处理日志开关设置"""
        if method != "POST":
            self.handler.send_error_response(405, "Method Not Allowed")
            return True

        try:
            data = self._read_json_body()
            log_enabled = data.get("log_enabled")

            if log_enabled is None:
                self.handler.send_error_response(400, "Missing log_enabled field")
                return True

            config_manager.set_log_enabled(log_enabled)
            self._send_json_response({"success": True, "log_enabled": log_enabled})
        except json.JSONDecodeError:
            self.handler.send_error_response(400, "Invalid JSON")
        return True

    def handle_add_model(self, method):
        """处理添加新模型"""
        if method != "POST":
            self.handler.send_error_response(405, "Method Not Allowed")
            return True

        try:
            data = self._read_json_body()
            success, result = config_manager.add_model(data)
            if success:
                self._send_json_response({"success": True, "model": result})
            else:
                self.handler.send_error_response(400, result)
        except json.JSONDecodeError:
            self.handler.send_error_response(400, "Invalid JSON")
        except Exception as e:
            self.handler.send_error_response(500, f"Error: {str(e)}")
        return True

    def handle_delete_model(self, method):
        """处理删除模型"""
        if method != "POST":
            self.handler.send_error_response(405, "Method Not Allowed")
            return True

        try:
            data = self._read_json_body()
            model_name = data.get("name")

            if not model_name:
                self.handler.send_error_response(400, "Missing name field")
                return True

            if config_manager.delete_model(model_name):
                self._send_json_response({"success": True})
            else:
                self.handler.send_error_response(404, f"Model '{model_name}' not found")
        except json.JSONDecodeError:
            self.handler.send_error_response(400, "Invalid JSON")
        except Exception as e:
            self.handler.send_error_response(500, f"Error: {str(e)}")
        return True

    def handle_edit_model(self, method):
        """处理编辑模型"""
        if method != "POST":
            self.handler.send_error_response(405, "Method Not Allowed")
            return True

        try:
            data = self._read_json_body()
            original_name = data.get("original_name")
            new_name = data.get("name")

            if not original_name or not new_name:
                self.handler.send_error_response(400, "Missing original_name or name field")
                return True

            if config_manager.update_model(original_name, data):
                self._send_json_response({"success": True})
            else:
                self.handler.send_error_response(404, f"Model '{original_name}' not found or name conflict")
        except json.JSONDecodeError:
            self.handler.send_error_response(400, "Invalid JSON")
        except Exception as e:
            self.handler.send_error_response(500, f"Error: {str(e)}")
        return True

    def handle_model_config(self, method):
        """处理单个模型配置查询"""
        parts = self.handler.path.split("/")
        if len(parts) < 4:
            self.handler.send_error_response(400, "Invalid path")
            return True

        model_name = urllib.parse.unquote(parts[3])
        model_config = config_manager.get_model_config(model_name)

        if model_config:
            self._send_json_response({"success": True, "model": model_config})
        else:
            self.handler.send_error_response(404, f"Model '{model_name}' not found")
        return True


class TokenMeterHandler(BaseHTTPRequestHandler):
    """HTTP 请求处理器"""

    def setup(self):
        super().setup()
        self.admin_handler = AdminHandler(self)

    def log_message(self, format, *args):
        print(f"[{self.log_date_time_string()}] {format % args}")

    def log_request(self, code='-', size='-'):
        if self.path == "/admin/status":
            return
        print(f"[{self.log_date_time_string()}] {self.command} {self.path} {code}")

    def send_error_response(self, code, message):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        response = json.dumps({"error": message}, ensure_ascii=False)
        self.wfile.write(response.encode("utf-8"))

    def verify_auth(self):
        auth_header = self.headers.get("Authorization", "")
        if not auth_header:
            return False, "missing"

        token = auth_header[7:] if auth_header.startswith("Bearer ") else auth_header
        if token in config_manager.get_auth_keys():
            return True, None
        return False, "invalid"

    def do_POST(self):
        if self.admin_handler.handle_request(self.path, "POST"):
            return
        self.handle_meter_request("POST")

    def do_GET(self):
        if self.path == "/admin" or self.path == "/admin/":
            self.handle_admin_page()
            return
        elif self.path == "/admin/status":
            self.handle_admin_status()
            return
        elif self.path.startswith("/admin/model_config/"):
            self.admin_handler.handle_model_config("GET")
            return
        self.handle_meter_request("GET")

    def handle_admin_page(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.end_headers()
        self.wfile.write(self.generate_admin_html().encode("utf-8"))

    def handle_admin_status(self):
        models = config_manager.get_models()
        stats = load_stats()
        status_data = []

        for model in models:
            model_name = model.get("name", "unknown")
            enabled = config_manager.get_model_enabled(model_name)
            usage = stats.get(model_name, {"count": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
            if isinstance(usage, int):
                usage = {"count": usage, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

            status_data.append({
                "name": model_name,
                "platform": model.get("platform", ""),
                "model": model.get("model", ""),
                "url": model.get("url", ""),
                "enabled": enabled,
                "count": usage.get("count", 0),
                "total_tokens": usage.get("total_tokens", 0),
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "limit_count": model.get("limit_count"),
                "limit_token": model.get("limit_token"),
                "score": model.get("score", 0)
            })

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            self.wfile.write(json.dumps({
                "models": status_data,
                "mode": config_manager.get_mode(),
                "log_enabled": config_manager.is_log_enabled()
            }, ensure_ascii=False).encode("utf-8"))
        except (ConnectionAbortedError, BrokenPipeError):
            pass

    def generate_admin_html(self):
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
            max-width: 1200px;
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
        .model-table-container {
            overflow-x: auto;
            border-radius: 12px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }
        .model-table {
            width: 100%;
            border-collapse: collapse;
            background: white;
        }
        .model-table th {
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 14px 12px;
            text-align: left;
            font-weight: 600;
            font-size: 14px;
            cursor: pointer;
            user-select: none;
            white-space: nowrap;
            position: relative;
        }
        .model-table th:hover {
            background: linear-gradient(135deg, #764ba2 0%, #667eea 100%);
        }
        .model-table th .sort-icon {
            margin-left: 6px;
            opacity: 0.7;
        }
        .model-table th.sorted .sort-icon {
            opacity: 1;
        }
        .model-table td {
            padding: 14px 12px;
            border-bottom: 1px solid #e8ecef;
            font-size: 13px;
            color: #333;
        }
        .model-table tr:hover {
            background: #f8f9fa;
        }
        .model-table tr:last-child td {
            border-bottom: none;
        }
        .model-name-cell {
            display: flex;
            align-items: center;
            gap: 8px;
            font-weight: 600;
        }
        .model-actions-cell {
            display: flex;
            gap: 6px;
        }
        .model-actions-cell .edit-btn,
        .model-actions-cell .delete-btn {
            width: 28px;
            height: 28px;
            font-size: 14px;
            padding: 0;
            display: flex;
            align-items: center;
            justify-content: center;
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
            transition: 0.4s;
            border-radius: 34px;
            z-index: 1;
        }
        .toggle-slider:before {
            position: absolute;
            content: "";
            height: 26px;
            width: 26px;
            left: 3px;
            bottom: 3px;
            background-color: white;
            transition: 0.4s;
            border-radius: 50%;
            box-shadow: 0 2px 4px rgba(0,0,0,0.3);
            z-index: 2;
        }
        input:checked + .toggle-slider {
            background-color: #4CAF50;
        }
        input:checked + .toggle-slider:before {
            transform: translateX(28px);
        }
        .toggle-switch.small {
            display: inline-block;
            width: 50px;
            height: 28px;
            margin: 0;
            vertical-align: middle;
        }
        .toggle-switch.small .toggle-slider {
            background-color: #e0e0e0 !important;
            border-radius: 28px;
        }
        .toggle-switch.small .toggle-slider:before {
            height: 22px;
            width: 22px;
            left: 3px;
            bottom: 3px;
            background-color: #fff;
            box-shadow: 0 2px 4px rgba(0,0,0,0.3);
        }
        .toggle-switch.small input:checked + .toggle-slider {
            background-color: #4CAF50 !important;
        }
        .toggle-switch.small input:checked + .toggle-slider:before {
            transform: translateX(19px);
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
        .log-section {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 20px;
            background: #f8f9fa;
            border-radius: 12px;
            margin-bottom: 25px;
        }
        .log-label {
            font-size: 16px;
            font-weight: 600;
            color: #333;
        }
        .log-description {
            font-size: 13px;
            color: #666;
            margin-top: 4px;
        }
        .log-section-small {
            display: flex;
            align-items: center;
            gap: 15px;
            padding: 15px 25px;
            background: #f8f9fa;
            border-radius: 12px;
            margin-left: 15px;
        }
        .log-label-small {
            font-size: 14px;
            font-weight: 600;
            color: #333;
            white-space: nowrap;
        }
        .add-model-btn {
            padding: 12px 30px;
            background: linear-gradient(135deg, #11998e 0%, #38ef7d 100%);
            color: white;
            border: none;
            border-radius: 8px;
            font-size: 16px;
            cursor: pointer;
            transition: transform 0.2s;
            flex: 1;
            max-width: 200px;
        }
        .add-model-btn:hover {
            transform: scale(1.05);
        }
        .refresh-btn {
            padding: 12px 30px;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            border: none;
            border-radius: 8px;
            font-size: 16px;
            cursor: pointer;
            transition: transform 0.2s;
            flex: 1;
            max-width: 200px;
        }
        .refresh-btn:hover {
            transform: scale(1.05);
        }
        .btn-container {
            display: flex;
            justify-content: center;
            align-items: center;
            gap: 15px;
            margin-top: 20px;
            flex-wrap: wrap;
        }
        @media (max-width: 768px) {
            .log-section-small {
                margin-left: 0;
                order: 3;
            }
            .btn-container {
                justify-content: center;
            }
        }
        .delete-btn {
            width: 40px;
            height: 40px;
            background: linear-gradient(135deg, #ff416c 0%, #ff4b2b 100%);
            color: white;
            border: none;
            border-radius: 8px;
            font-size: 18px;
            cursor: pointer;
            transition: all 0.2s;
            display: flex;
            align-items: center;
            justify-content: center;
        }
        .delete-btn:hover {
            transform: scale(1.1);
            box-shadow: 0 4px 15px rgba(255, 75, 43, 0.4);
        }
        .edit-btn {
            width: 40px;
            height: 40px;
            background: linear-gradient(135deg, #4facfe 0%, #00f2fe 100%);
            color: white;
            border: none;
            border-radius: 8px;
            font-size: 18px;
            cursor: pointer;
            transition: all 0.2s;
            display: flex;
            align-items: center;
            justify-content: center;
        }
        .edit-btn:hover {
            transform: scale(1.1);
            box-shadow: 0 4px 15px rgba(79, 172, 254, 0.4);
        }
        .modal-overlay {
            display: none;
            position: fixed;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            background: rgba(0, 0, 0, 0.5);
            z-index: 1000;
            justify-content: center;
            align-items: center;
        }
        .modal-overlay.show {
            display: flex;
        }
        .modal {
            background: white;
            border-radius: 16px;
            padding: 30px;
            width: 90%;
            max-width: 500px;
            max-height: 90vh;
            overflow-y: auto;
            box-shadow: 0 20px 60px rgba(0, 0, 0, 0.3);
        }
        .modal-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 20px;
        }
        .modal-header h2 {
            font-size: 20px;
            color: #333;
            margin: 0;
        }
        .modal-close {
            background: none;
            border: none;
            font-size: 24px;
            cursor: pointer;
            color: #999;
            padding: 0;
            width: 30px;
            height: 30px;
            display: flex;
            align-items: center;
            justify-content: center;
        }
        .modal-close:hover {
            color: #333;
        }
        .form-group {
            margin-bottom: 15px;
        }
        .form-group label {
            display: block;
            margin-bottom: 5px;
            font-weight: 600;
            color: #333;
            font-size: 14px;
        }
        .form-group input,
        .form-group select {
            width: 100%;
            padding: 10px 12px;
            border: 2px solid #e0e0e0;
            border-radius: 8px;
            font-size: 14px;
            box-sizing: border-box;
            transition: border-color 0.2s;
        }
        .form-group input:focus,
        .form-group select:focus {
            outline: none;
            border-color: #667eea;
        }
        .form-group .hint {
            font-size: 12px;
            color: #666;
            margin-top: 4px;
        }
        .form-row {
            display: flex;
            gap: 15px;
        }
        .form-row .form-group {
            flex: 1;
        }
        .modal-footer {
            display: flex;
            gap: 10px;
            justify-content: space-between;
            margin-top: 20px;
        }
        .modal-footer-left {
            display: flex;
            gap: 10px;
        }
        .modal-footer-right {
            display: flex;
            gap: 10px;
        }
        .btn-cancel {
            padding: 10px 20px;
            background: #f5f5f5;
            color: #333;
            border: none;
            border-radius: 8px;
            cursor: pointer;
            font-size: 14px;
        }
        .btn-cancel:hover {
            background: #e0e0e0;
        }
        .btn-submit {
            padding: 10px 20px;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            border: none;
            border-radius: 8px;
            cursor: pointer;
            font-size: 14px;
        }
        .btn-submit:hover {
            opacity: 0.9;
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
                    <option value="priority">⭐ 专一模式 - 始终使用权重最高的启用模型，优先保障高质量</option>
                </select>
            </div>
            <div class="model-table-container">
                <table class="model-table">
                    <thead>
                        <tr>
                            <th onclick="sortTable('status')">状态 <span class="sort-icon">🔽</span></th>
                            <th onclick="sortTable('name')">名称 <span class="sort-icon">🔽</span></th>
                            <th onclick="sortTable('platform')">平台 <span class="sort-icon">🔽</span></th>
                            <th onclick="sortTable('model')">模型 <span class="sort-icon">🔽</span></th>
                            <th onclick="sortTable('score')">权重 <span class="sort-icon">🔽</span></th>
                            <th onclick="sortTable('count')">调用次数 <span class="sort-icon">🔽</span></th>
                            <th onclick="sortTable('tokens')">Token 消耗 <span class="sort-icon">🔽</span></th>
                            <th>操作</th>
                        </tr>
                    </thead>
                    <tbody id="modelList">
                        <tr><td colspan="8" style="text-align: center; padding: 40px; color: #999;">加载中...</td></tr>
                    </tbody>
                </table>
            </div>
            <div class="btn-container">
                <button class="add-model-btn" onclick="showAddModal()">➕ 添加新模型</button>
                <button class="refresh-btn" onclick="loadModels()">🔄 刷新数据</button>
                <div class="log-section-small">
                    <span class="log-label-small">📝 记录日志 (interaction_log.jsonl)</span>
                    <label class="toggle-switch">
                        <input type="checkbox" id="logToggle" onchange="toggleLog(this.checked)">
                        <span class="toggle-slider"></span>
                    </label>
                </div>
            </div>
            <p class="last-update" id="lastUpdate"></p>
        </div>
    </div>

    <!-- 添加模型弹窗 -->
    <div class="modal-overlay" id="addModal">
        <div class="modal">
            <div class="modal-header">
                <h2>➕ 添加新模型</h2>
                <button class="modal-close" onclick="closeAddModal()">×</button>
            </div>
            <div class="modal-body">
                <form id="addModelForm" onsubmit="addModel(event)">
                    <div class="form-row">
                        <div class="form-group">
                            <label for="modelName">名称 *</label>
                            <input type="text" id="modelName" name="name" required placeholder="例如：Qwen3.5-27B">
                            <div class="hint">用于标识模型的名称</div>
                        </div>
                        <div class="form-group">
                            <label for="modelPlatform">平台</label>
                            <input type="text" id="modelPlatform" name="platform" placeholder="例如：OpenRouter">
                            <div class="hint">可选，模型所属平台</div>
                        </div>
                    </div>
                    <div class="form-group">
                        <label for="modelUrl">API 地址 *</label>
                        <input type="url" id="modelUrl" name="url" required placeholder="https://api.example.com/v1">
                        <div class="hint">模型 API 的基础 URL</div>
                    </div>
                    <div class="form-group">
                        <label for="modelKey">API Key *</label>
                        <input type="text" id="modelKey" name="key" required placeholder="sk-xxx">
                        <div class="hint">访问 API 所需的密钥</div>
                    </div>
                    <div class="form-group">
                        <label for="modelModel">模型 *</label>
                        <input type="text" id="modelModel" name="model" required placeholder="qwen-3.5-27b">
                        <div class="hint">发送给 API 的 model 参数值</div>
                    </div>
                    <div class="form-row">
                        <div class="form-group">
                            <label for="modelScore">权重</label>
                            <input type="number" id="modelScore" name="score" value="80" min="0" max="100">
                            <div class="hint">专一模式下的优先级</div>
                        </div>
                        <div class="form-group">
                            <label for="modelLimitCount">次数上限</label>
                            <input type="number" id="modelLimitCount" name="limit_count" value="0" min="0">
                            <div class="hint">0 表示不限制</div>
                        </div>
                    </div>
                    <div class="form-group">
                        <label for="modelLimitToken">Token 上限</label>
                        <input type="number" id="modelLimitToken" name="limit_token" value="0" min="0">
                        <div class="hint">0 表示不限制</div>
                    </div>
                    <div class="modal-footer">
                        <button type="button" class="btn-cancel" onclick="closeAddModal()">取消</button>
                        <button type="submit" class="btn-submit">添加</button>
                    </div>
                </form>
            </div>
        </div>
    </div>

    <!-- 编辑模型弹窗 -->
    <div class="modal-overlay" id="editModal">
        <div class="modal">
            <div class="modal-header">
                <h2>✏️ 编辑模型</h2>
                <button class="modal-close" onclick="closeEditModal()">×</button>
            </div>
            <div class="modal-body">
                <form id="editModelForm" onsubmit="editModel(event)">
                    <input type="hidden" id="editOriginalName">
                    <div class="form-row">
                        <div class="form-group">
                            <label for="editModelName">名称 *</label>
                            <input type="text" id="editModelName" name="name" required placeholder="例如：Qwen3.5-27B">
                            <div class="hint">用于标识模型的名称</div>
                        </div>
                        <div class="form-group">
                            <label for="editModelPlatform">平台</label>
                            <input type="text" id="editModelPlatform" name="platform" placeholder="例如：OpenRouter">
                            <div class="hint">可选，模型所属平台</div>
                        </div>
                    </div>
                    <div class="form-group">
                        <label for="editModelUrl">API 地址 *</label>
                        <input type="url" id="editModelUrl" name="url" required placeholder="https://api.example.com/v1">
                        <div class="hint">模型 API 的基础 URL</div>
                    </div>
                    <div class="form-group">
                        <label for="editModelKey">API Key *</label>
                        <input type="text" id="editModelKey" name="key" required placeholder="sk-xxx">
                        <div class="hint">访问 API 所需的密钥</div>
                    </div>
                    <div class="form-group">
                        <label for="editModelModel">模型 *</label>
                        <input type="text" id="editModelModel" name="model" required placeholder="qwen-3.5-27b">
                        <div class="hint">发送给 API 的 model 参数值</div>
                    </div>
                    <div class="form-row">
                        <div class="form-group">
                            <label for="editModelScore">权重</label>
                            <input type="number" id="editModelScore" name="score" min="0" max="100">
                            <div class="hint">专一模式下的优先级</div>
                        </div>
                        <div class="form-group">
                            <label for="editModelLimitCount">次数上限</label>
                            <input type="number" id="editModelLimitCount" name="limit_count" min="0">
                            <div class="hint">0 表示不限制</div>
                        </div>
                    </div>
                    <div class="form-group">
                        <label for="editModelLimitToken">Token 上限</label>
                        <input type="number" id="editModelLimitToken" name="limit_token" min="0">
                        <div class="hint">0 表示不限制</div>
                    </div>
                    <div class="modal-footer">
                        <div class="modal-footer-left">
                            <button type="button" class="btn-submit" style="background: linear-gradient(135deg, #11998e 0%, #38ef7d 100%);" onclick="duplicateModel()">复制模型</button>
                        </div>
                        <div class="modal-footer-right">
                            <button type="button" class="btn-cancel" onclick="closeEditModal()">取消</button>
                            <button type="submit" class="btn-submit">保存</button>
                        </div>
                    </div>
                </form>
            </div>
        </div>
    </div>

    <script>
        function showAddModal() {
            document.getElementById("addModal").classList.add("show");
        }

        function closeAddModal() {
            document.getElementById("addModal").classList.remove("show");
            document.getElementById("addModelForm").reset();
        }

        function showEditModal(modelName) {
            const encodedName = encodeURIComponent(modelName);
            fetch("/admin/model_config/" + encodedName)
                .then(res => res.json())
                .then(data => {
                    if (data.success && data.model) {
                        const model = data.model;
                        document.getElementById("editOriginalName").value = model.name;
                        document.getElementById("editModelName").value = model.name;
                        document.getElementById("editModelPlatform").value = model.platform || "";
                        document.getElementById("editModelUrl").value = model.url;
                        document.getElementById("editModelKey").value = model.key;
                        document.getElementById("editModelModel").value = model.model;
                        document.getElementById("editModelScore").value = model.score || 80;
                        document.getElementById("editModelLimitCount").value = model.limit_count || 0;
                        document.getElementById("editModelLimitToken").value = model.limit_token || 0;
                        // 存储原始开关状态
                        window.editModelSwitchon = model.switchon;
                        document.getElementById("editModal").classList.add("show");
                    } else {
                        alert("获取模型信息失败：" + (data.error || "未知错误"));
                    }
                })
                .catch(err => {
                    alert("获取模型信息失败：" + err);
                });
        }

        function closeEditModal() {
            document.getElementById("editModal").classList.remove("show");
            document.getElementById("editModelForm").reset();
            window.editModelSwitchon = undefined;
        }

        function duplicateModel() {
            const originalName = document.getElementById("editOriginalName").value;
            let newName = generateDuplicateName(originalName);

            const formData = {
                name: newName,
                platform: document.getElementById("editModelPlatform").value,
                url: document.getElementById("editModelUrl").value,
                key: document.getElementById("editModelKey").value,
                model: document.getElementById("editModelModel").value,
                score: parseInt(document.getElementById("editModelScore").value) || 80,
                limit_count: parseInt(document.getElementById("editModelLimitCount").value) || 0,
                limit_token: parseInt(document.getElementById("editModelLimitToken").value) || 0,
                switchon: true
            };

            // 如果名称已存在，循环尝试下一个名称
            tryDuplicate(formData, originalName);
        }

        function tryDuplicate(formData, originalName) {
            fetch("/admin/add_model", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(formData)
            })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    closeEditModal();
                    loadModels();
                } else if (data.error && data.error.includes("already exists")) {
                    // 名称已存在，尝试下一个数字
                    let counter = parseInt(formData.name.replace(originalName + "_copy", "")) || 1;
                    counter++;
                    formData.name = originalName + "_copy" + counter;
                    tryDuplicate(formData, originalName);
                } else {
                    alert("复制失败：" + (data.error || "未知错误"));
                }
            })
            .catch(err => {
                alert("复制失败：" + err);
            });
        }

        function generateDuplicateName(originalName) {
            let counter = 1;
            let newName = originalName + "_copy" + counter;
            while (currentModels.some(m => m.name === newName)) {
                counter++;
                newName = originalName + "_copy" + counter;
            }
            return newName;
        }

        function addModel(event) {
            event.preventDefault();

            const formData = {
                name: document.getElementById("modelName").value,
                platform: document.getElementById("modelPlatform").value,
                url: document.getElementById("modelUrl").value,
                key: document.getElementById("modelKey").value,
                model: document.getElementById("modelModel").value,
                score: parseInt(document.getElementById("modelScore").value) || 80,
                limit_count: parseInt(document.getElementById("modelLimitCount").value) || 0,
                limit_token: parseInt(document.getElementById("modelLimitToken").value) || 0,
                switchon: true
            };

            fetch("/admin/add_model", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(formData)
            })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    alert("模型添加成功！");
                    closeAddModal();
                    loadModels();
                } else {
                    alert("添加失败：" + (data.error || "未知错误"));
                }
            })
            .catch(err => {
                alert("添加失败：" + err);
            });
        }

        function loadModels() {
            fetch("/admin/status")
                .then(res => res.json())
                .then(data => {
                    renderModels(data.models);
                    // 如果有排序设置，重新应用排序
                    if (sortColumn) {
                        sortTable(sortColumn, true);
                    }
                    updateModeSelect(data.mode);
                    updateLogToggle(data.log_enabled);
                    updateLastRefresh();
                })
                .catch(err => {
                    document.getElementById("modelList").innerHTML =
                        '<li style="text-align: center; padding: 40px; color: #c62828;">加载失败：' + err + '</li>';
                });
        }

        function updateModeSelect(mode) {
            const select = document.getElementById("modeSelect");
            select.value = mode;
        }

        function updateLogToggle(logEnabled) {
            const toggle = document.getElementById("logToggle");
            toggle.checked = logEnabled;
        }

        function toggleLog(enabled) {
            fetch("/admin/log", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ log_enabled: enabled })
            })
            .then(res => res.json())
            .then(data => {
                if (!data.success) {
                    alert("更新失败");
                    loadModels();
                }
            })
            .catch(err => {
                alert("更新失败：" + err);
                loadModels();
            });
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
                if (!data.success) {
                    alert("更新失败");
                    loadModels();
                }
            })
            .catch(err => {
                alert("更新失败：" + err);
                loadModels();
            });
        }

        let currentModels = [];
        let sortColumn = null;
        let sortAscending = false;
        let originalModels = [];

        function sortTable(column, keepDirection = false) {
            if (!keepDirection) {
                if (sortColumn === column) {
                    sortAscending = !sortAscending;
                } else {
                    sortColumn = column;
                    sortAscending = true;
                }
            }

            const getValue = (model) => {
                switch (column) {
                    case 'status': return model.enabled ? 1 : 0;
                    case 'name': return model.name.toLowerCase();
                    case 'platform': return (model.platform || "").toLowerCase();
                    case 'model': return model.model.toLowerCase();
                    case 'score': return model.score || 0;
                    case 'count': return model.count || 0;
                    case 'tokens': return model.total_tokens || 0;
                    default: return 0;
                }
            };

            // 从原始数据排序
            currentModels = [...originalModels];
            currentModels.sort((a, b) => {
                const aVal = getValue(a);
                const bVal = getValue(b);
                if (aVal < bVal) return sortAscending ? -1 : 1;
                if (aVal > bVal) return sortAscending ? 1 : -1;
                return 0;
            });

            renderModels(currentModels, false);
            updateSortIcons();
        }

        function updateSortIcons() {
            document.querySelectorAll('.model-table th').forEach((th, index) => {
                th.classList.remove('sorted');
                const icon = th.querySelector('.sort-icon');
                if (icon) {
                    const columns = ['status', 'name', 'platform', 'model', 'score', 'count', 'tokens'];
                    if (columns[index] === sortColumn) {
                        th.classList.add('sorted');
                        icon.textContent = sortAscending ? '🔼' : '🔽';
                    } else {
                        icon.textContent = '🔽';
                    }
                }
            });
        }

        function renderModels(models, saveOriginal = true) {
            if (saveOriginal) {
                originalModels = [...models];
            }
            const tbody = document.getElementById("modelList");
            if (models.length === 0) {
                tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; padding: 40px; color: #999;">暂无模型配置</td></tr>';
                return;
            }

            function formatNumber(num) {
                if (num >= 100000000) {
                    return (num / 100000000).toFixed(2) + "M";
                } else if (num >= 100000) {
                    return (num / 1000).toFixed(2) + "K";
                }
                return num.toString();
            }

            tbody.innerHTML = models.map(model => {
                const countPercent = model.limit_count && model.limit_count > 0 ? (model.count / model.limit_count * 100) : 0;
                let countClass = "usage-normal";
                if (model.limit_count && model.limit_count > 0 && countPercent >= 80) countClass = "usage-danger";
                else if (model.limit_count && model.limit_count > 0 && countPercent >= 50) countClass = "usage-warning";

                const countText = model.limit_count && model.limit_count > 0 ? `${model.count}/${model.limit_count}` : `${model.count}/∞`;

                const tokenPercent = model.limit_token && model.limit_token > 0 ? (model.total_tokens / model.limit_token * 100) : 0;
                let tokenClass = "usage-normal";
                if (model.limit_token && model.limit_token > 0 && tokenPercent >= 80) tokenClass = "usage-danger";
                else if (model.limit_token && model.limit_token > 0 && tokenPercent >= 50) tokenClass = "usage-warning";

                const tokenText = model.limit_token && model.limit_token > 0
                    ? `${formatNumber(model.total_tokens)}/${formatNumber(model.limit_token)}`
                    : `${formatNumber(model.total_tokens)}/∞`;

                return `
                <tr>
                    <td>
                        <label class="toggle-switch small" style="margin: 0;">
                            <input type="checkbox" ${model.enabled ? "checked" : ""}
                                   onchange="toggleModel('${escapeHtml(model.name)}', this.checked)">
                            <span class="toggle-slider"></span>
                        </label>
                    </td>
                    <td>
                        <div class="model-name-cell">
                            ${escapeHtml(model.name)}
                        </div>
                    </td>
                    <td>
                        <div style="color: #666; font-size: 13px;">${escapeHtml(model.platform || "-")}</div>
                    </td>
                    <td>
                        <div style="color: #666; font-size: 13px;">${escapeHtml(model.model)}</div>
                    </td>
                    <td>⭐ ${model.score || 0}</td>
                    <td>
                        <span class="usage-badge ${countClass}" title="${countText}">${countText}</span>
                    </td>
                    <td>
                        <span class="usage-badge ${tokenClass}" title="${tokenText}">${tokenText}</span>
                    </td>
                    <td>
                        <div class="model-actions-cell">
                            <button class="edit-btn" onclick="showEditModal('${escapeHtml(model.name)}')" title="编辑模型">✏️</button>
                            <button class="delete-btn" onclick="deleteModel('${escapeHtml(model.name)}')" title="删除模型">🗑️</button>
                        </div>
                    </td>
                </tr>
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
                if (!data.success) {
                    alert("更新失败");
                    loadModels();
                }
            })
            .catch(err => {
                alert("更新失败：" + err);
                loadModels();
            });
        }

        function deleteModel(name) {
            if (!confirm(`确定要删除模型 "${name}" 吗？\\n\\n此操作不可恢复！`)) {
                return;
            }

            fetch("/admin/delete_model", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ name: name })
            })
            .then(res => res.json())
            .then(data => {
                if (!data.success) {
                    alert("删除失败：" + (data.error || "未知错误"));
                }
            })
            .catch(err => {
                alert("删除失败：" + err);
            });
        }

        function editModel(event) {
            event.preventDefault();

            const originalName = document.getElementById("editOriginalName").value;
            const formData = {
                original_name: originalName,
                name: document.getElementById("editModelName").value,
                platform: document.getElementById("editModelPlatform").value,
                url: document.getElementById("editModelUrl").value,
                key: document.getElementById("editModelKey").value,
                model: document.getElementById("editModelModel").value,
                score: parseInt(document.getElementById("editModelScore").value) || 80,
                limit_count: parseInt(document.getElementById("editModelLimitCount").value) || 0,
                limit_token: parseInt(document.getElementById("editModelLimitToken").value) || 0,
                switchon: window.editModelSwitchon !== undefined ? window.editModelSwitchon : true
            };

            fetch("/admin/edit_model", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(formData)
            })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    closeEditModal();
                    loadModels();
                } else {
                    alert("更新失败：" + (data.error || "未知错误"));
                }
            })
            .catch(err => {
                alert("更新失败：" + err);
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

        setInterval(loadModels, 3000);
        loadModels();
    </script>
</body>
</html>'''

    def handle_meter_request(self, method):
        if not self.path.startswith("/v1"):
            self.send_error_response(404, "Not Found")
            return

        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')
            return

        auth_valid, auth_error = self.verify_auth()
        if not auth_valid:
            self.send_error_response(401 if auth_error == "missing" else 403,
                                     "Unauthorized" if auth_error == "missing" else "Forbidden")
            return

        body = None
        client_request = None
        stream_mode = False

        if method == "POST":
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length)
            try:
                client_request = json.loads(body.decode("utf-8"))
                stream_mode = client_request.get("stream", False)
            except json.JSONDecodeError:
                self.send_error_response(400, "Invalid JSON")
                return

        forward_request = client_request.copy() if client_request else None
        last_error = None
        retry_count = 0
        start_time = time.time()

        while True:
            

            model_config = config_manager.get_next_model()
            if not model_config:
                self.send_error_response(502 if last_error else 503,
                                         f"All models failed: {last_error}" if last_error else "No models configured")
                print(f"{COLOR_RED}[访问失败] 无可用模型{COLOR_RESET}")
                return
            
            print(f"{COLOR_PURPLE}[访问开始] 模型 {model_config.get('platform', 'unknown')}.{model_config['name']} {'流式' if stream_mode else '非流式'} [{retry_count}]{COLOR_RESET}")
            
            if forward_request:
                forward_request["model"] = model_config["model"]

            parsed_url = urllib.parse.urlparse(model_config["url"])
            host = parsed_url.hostname
            port = parsed_url.port or (443 if parsed_url.scheme == "https" else 80)
            base_path = parsed_url.path.rstrip("/")

            path_parts = self.path.split("?")
            backend_path = base_path + path_parts[0][3:]
            if len(path_parts) > 1:
                backend_path += "?" + path_parts[1]

            conn = http.client.HTTPSConnection(host, port, timeout=30) if parsed_url.scheme == "https" \
                else http.client.HTTPConnection(host, port, timeout=30)

            try:
                headers = {"Authorization": f"Bearer {model_config['key']}"}
                if method == "POST":
                    headers["Content-Type"] = "application/json"

                request_body = json.dumps(forward_request, ensure_ascii=False).encode("utf-8") if forward_request else None
                conn.request(method, backend_path, body=request_body, headers=headers)
                response = conn.getresponse()

                if response.status == 200:
                    if stream_mode:
                        self._handle_stream_response(response, model_config, forward_request)
                    else:
                        self._handle_normal_response(response, model_config, forward_request)

                    conn.close()
                    elapsed = time.time() - start_time
                    print(f"{COLOR_GREEN}[访问结束] 模型 {model_config.get('platform', 'unknown')}.{model_config['name']} 成功 {elapsed:.2f}s{COLOR_RESET}")
                    return
                else:
                    last_error = f"Model {model_config['name']} returned {response.status}"
                    response_body = response.read().decode('utf-8', errors='ignore')
                    elapsed = time.time() - start_time
                    print(f"{COLOR_RED}[访问异常] 模型 {model_config.get('platform', 'unknown')}.{model_config['name']} 返回错误：{response.status}{response_body} {elapsed:.2f}s{COLOR_RESET}")
                    conn.close()
                    retry_count += 1

            except Exception as e:
                last_error = str(e)
                elapsed = time.time() - start_time
                print(f"{COLOR_RED}[访问异常] 模型 {model_config.get('platform', 'unknown')}.{model_config['name']} 请求失败：{e} {elapsed:.2f}s{COLOR_RESET}")
                conn.close()
                retry_count += 1

    def _handle_stream_response(self, response, model_config, request_data):
        """处理流式响应"""
        self.send_response(response.status)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        chunks = []
        try:
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                chunks.append(chunk)
                self.wfile.write(chunk)
                self.wfile.flush()
        except Exception as stream_err:
            print(f"流式传输中断：{stream_err}")

        full_response = b"".join(chunks).decode("utf-8", errors="ignore")
        prompt_tokens, completion_tokens, total_tokens = 0, 0, 0
        merged_content, merged_reasoning_content = "", ""
        merged_tool_calls = {}
        last_chunk_data = None
        finish_reason = "stop"

        for line in full_response.split("\n"):
            line = line.strip()
            if line.startswith("data: "):
                data_str = line[6:]
                if data_str == "[DONE]":
                    continue
                try:
                    data = json.loads(data_str)
                    last_chunk_data = data

                    if "usage" in data and data["usage"]:
                        usage = data["usage"]
                        prompt_tokens = usage.get("prompt_tokens", 0)
                        completion_tokens = usage.get("completion_tokens", 0)
                        total_tokens = usage.get("total_tokens", 0)

                    if "choices" in data and len(data["choices"]) > 0:
                        choice = data["choices"][0]
                        delta = choice.get("delta", {})

                        if delta.get("content"):
                            merged_content += delta["content"]
                        if delta.get("reasoning_content"):
                            merged_reasoning_content += delta["reasoning_content"]

                        if delta.get("tool_calls"):
                            for tc in delta["tool_calls"]:
                                idx = tc.get("index", 0)
                                if idx not in merged_tool_calls:
                                    merged_tool_calls[idx] = {
                                        "id": tc.get("id", ""),
                                        "type": tc.get("type", "function"),
                                        "function": {"name": "", "arguments": ""}
                                    }
                                if tc.get("id"):
                                    merged_tool_calls[idx]["id"] = tc["id"]
                                if tc.get("type"):
                                    merged_tool_calls[idx]["type"] = tc["type"]
                                if tc.get("function"):
                                    if tc["function"].get("name"):
                                        merged_tool_calls[idx]["function"]["name"] = tc["function"]["name"]
                                    if tc["function"].get("arguments"):
                                        merged_tool_calls[idx]["function"]["arguments"] += tc["function"]["arguments"]

                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
                except json.JSONDecodeError:
                    continue

        save_token_stats(model_config.get("name", "unknown"), prompt_tokens, completion_tokens, total_tokens)

        message = {"role": "assistant", "content": merged_content}
        if merged_reasoning_content:
            message["reasoning_content"] = merged_reasoning_content
        if merged_tool_calls:
            message["tool_calls"] = [
                {"id": tc["id"], "type": tc["type"], "function": {"name": tc["function"]["name"], "arguments": tc["function"]["arguments"]}}
                for tc in merged_tool_calls.values()
            ]

        merged_response = {
            "streamed": True,
            "id": last_chunk_data.get("id", "") if last_chunk_data else "",
            "object": "chat.completion",
            "created": last_chunk_data.get("created", 0) if last_chunk_data else 0,
            "model": last_chunk_data.get("model", "") if last_chunk_data else "",
            "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": total_tokens}
        }

        log_interaction(request_data, merged_response, model_config, response.status,
                       prompt_tokens, completion_tokens, total_tokens)
        try:
            self.wfile.flush()
        except:
            pass

    def _handle_normal_response(self, response, model_config, request_data):
        """处理普通响应"""
        response_body = response.read()
        prompt_tokens, completion_tokens, total_tokens = 0, 0, 0
        response_data = None

        try:
            response_data = json.loads(response_body.decode("utf-8"))
            usage = response_data.get("usage", {})
            if usage:
                prompt_tokens = usage.get("prompt_tokens", 0)
                completion_tokens = usage.get("completion_tokens", 0)
                total_tokens = usage.get("total_tokens", 0)
        except:
            response_data = {"raw": response_body.decode("utf-8", errors="ignore")}

        save_token_stats(model_config.get("name", "unknown"), prompt_tokens, completion_tokens, total_tokens)
        log_interaction(request_data, response_data, model_config, response.status,
                       prompt_tokens, completion_tokens, total_tokens)

        self.send_response(response.status)
        for header, value in response.getheaders():
            if header.lower() not in ["transfer-encoding", "connection"]:
                self.send_header(header, value)
        self.end_headers()
        self.wfile.write(response_body)


def main():
    global config_manager

    try:
        config_manager = ConfigManager()
    except FileNotFoundError:
        print(f"错误：配置文件 {CONFIG_FILE} 不存在")
        return
    except json.JSONDecodeError:
        print(f"错误：配置文件 {CONFIG_FILE} 格式不正确")
        return

    port = config_manager.get_listen_port()
    server = ThreadingHTTPServer(("", port), TokenMeterHandler)

    hostname = socket.gethostname()
    ip = socket.gethostbyname_ex(hostname)[2][0]

    print(f"Token Meter 启动成功")
    print("===== 使用配置 =====")
    print("在其他工具中配置以下信息以使用本服务：")
    print(f"  - url: http://{ip}:{port}/v1")
    print(f"  - key: {config_manager.get_auth_keys()[0] if config_manager.get_auth_keys() else '无'}")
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
