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
config = None
model_cycle = None


def get_mode():
    """获取当前模式"""
    return config.get("mode", "round")


def set_mode(mode):
    """设置当前模式"""
    if mode in ["round", "priority"]:
        config["mode"] = mode
        save_config()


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


def load_config():
    """加载配置文件"""
    global config, model_cycle
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = json.load(f)

    # 创建模型轮询器
    models = config.get("models", [])
    if models:
        model_cycle = cycle(range(len(models)))


def set_model_enabled(model_name, enabled):
    """设置模型的启用状态"""
    for model in config.get("models", []):
        if model.get("name") == model_name:
            model["switchon"] = enabled
            break
    save_config()


def get_model_enabled(model_name):
    """获取模型的启用状态"""
    for model in config.get("models", []):
        if model.get("name") == model_name:
            return model.get("switchon", True)
    return True


def save_config():
    """保存配置到 config.json"""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存配置失败：{e}")


def get_next_model():
    """获取下一个可用的模型配置（跳过未启用和达到调用上限的模型）"""
    global model_cycle
    if model_cycle is None:
        return None

    models = config.get("models", [])
    if not models:
        return None

    # 读取 stats 文件
    stats = load_stats()

    # 获取所有可用的模型（启用且未达上限）
    available_models = []
    for index, model in enumerate(models):
        model_name = model.get("name", "unknown")

        # 检查模型是否启用
        if not get_model_enabled(model_name):
            continue

        # 获取 usage 数据
        current_usage = stats.get(model_name, {"count": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
        limit_count = model.get("limit_count")
        limit_token = model.get("limit_token")
        
        # limit_count 为 0 或不存在表示不限制
        if limit_count and limit_count > 0:
            if current_usage.get("count", 0) >= limit_count:
                print(f"{COLOR_RED}模型 {model_name} 今日调用次数已达上限 ({current_usage.get('count', 0)}/{limit_count})，跳过{COLOR_RESET}")
                continue
        
        # limit_token 为 0 或不存在表示不限制
        if limit_token and limit_token > 0:
            if current_usage.get("total_tokens", 0) >= limit_token:
                print(f"{COLOR_RED}模型 {model_name} 今日 token 消耗已达上限 ({current_usage.get('total_tokens', 0)}/{limit_token})，跳过{COLOR_RESET}")
                continue

        available_models.append((index, model, current_usage))

    if not available_models:
        print(f"{COLOR_RED}所有模型今日调用次数均已达上限或全部未启用{COLOR_RESET}")
        return None

    # 根据模式选择模型
    if get_mode() == "priority":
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
            limit_token = model.get("limit_token")
            count_str = f"{current_usage.get('count', 0)}/{limit_count if limit_count else '∞'}"
            token_str = f"{current_usage.get('total_tokens', 0)}/{limit_token if limit_token else '∞'}"
            print(f"{COLOR_GREEN}使用模型 {index}：{model.get('name', 'unknown')} (score={best_score}, count={count_str}, tokens={token_str}){COLOR_RESET}")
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
            current_usage = stats.get(model_name, {"count": 0}).get("count", 0)
            if limit_count is not None and limit_count > 0:
                if current_usage >= limit_count:
                    print(f"{COLOR_RED}模型 {model_name} 今日调用次数已达上限 ({current_usage}/{limit_count})，跳过{COLOR_RESET}")
                    tried_count += 1
                    continue

            print(f"使用模型 {index}：{model_name} ({current_usage}/{limit_count if limit_count else '∞'}){COLOR_RESET}")
            return model

    # 所有模型都达到上限或未启用
    print(f"{COLOR_RED}所有模型今日调用次数均已达上限或全部未启用{COLOR_RESET}")
    return None


def save_token_stats(model_name, prompt_tokens, completion_tokens, total_tokens):
    """保存模型 token 消耗统计到 stats 目录"""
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
    # 检查日志开关是否开启
    if not config.get("log_enabled", True):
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
        elif self.path == "/admin/log":
            self.handle_admin_log()
            return
        elif self.path == "/admin/add_model":
            self.handle_admin_add_model()
            return
        elif self.path == "/admin/delete_model":
            self.handle_admin_delete_model()
            return
        elif self.path == "/admin/edit_model":
            self.handle_admin_edit_model()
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
        elif self.path.startswith("/admin/model_config/"):
            self.handle_admin_model_config()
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

        # 读取 stats 文件
        stats = load_stats()

        for model in models:
            model_name = model.get("name", "unknown")
            enabled = get_model_enabled(model_name)
            usage = stats.get(model_name, {"count": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
            # 兼容旧格式
            if isinstance(usage, int):
                usage = {"count": usage, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            limit_count = model.get("limit_count")
            limit_token = model.get("limit_token")
            score = model.get("score", 0)

            status_data.append({
                "name": model_name,
                "model": model.get("model", ""),
                "url": model.get("url", ""),
                "enabled": enabled,
                "count": usage.get("count", 0),
                "total_tokens": usage.get("total_tokens", 0),
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "limit_count": limit_count,
                "limit_token": limit_token,
                "score": score
            })

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            self.wfile.write(json.dumps({
                "models": status_data,
                "mode": get_mode(),
                "log_enabled": config.get("log_enabled", True)
            }, ensure_ascii=False).encode("utf-8"))
        except ConnectionAbortedError:
            pass  # 客户端断开连接，忽略

    def handle_admin_model_config(self):
        """处理单个模型配置查询 API（包含 API Key，用于编辑）"""
        # 从路径中提取模型名称（URL 编码的）
        parts = self.path.split("/")
        if len(parts) < 4:
            self.send_error_response(400, "Invalid path")
            return

        model_name = urllib.parse.unquote(parts[3])

        # 查找模型配置
        models = config.get("models", [])
        for model in models:
            if model.get("name") == model_name:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "model": {
                        "name": model.get("name", ""),
                        "url": model.get("url", ""),
                        "key": model.get("key", ""),
                        "model": model.get("model", ""),
                        "score": model.get("score", 80),
                        "limit_count": model.get("limit_count", 0),
                        "limit_token": model.get("limit_token", 0),
                        "switchon": model.get("switchon", True)
                    }
                }, ensure_ascii=False).encode("utf-8"))
                return

        self.send_error_response(404, f"Model '{model_name}' not found")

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

    def handle_admin_log(self):
        """处理日志开关设置 API"""
        if self.command != "POST":
            self.send_error_response(405, "Method Not Allowed")
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        try:
            data = json.loads(body.decode("utf-8"))
            log_enabled = data.get("log_enabled")

            if log_enabled is None:
                self.send_error_response(400, "Missing log_enabled field")
                return

            # 更新配置
            config["log_enabled"] = log_enabled
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, ensure_ascii=False, indent=2)

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"success": True, "log_enabled": log_enabled}, ensure_ascii=False).encode("utf-8"))
        except json.JSONDecodeError:
            self.send_error_response(400, "Invalid JSON")

    def handle_admin_add_model(self):
        """处理添加新模型 API"""
        if self.command != "POST":
            self.send_error_response(405, "Method Not Allowed")
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        try:
            data = json.loads(body.decode("utf-8"))
            
            # 验证必填字段
            required_fields = ["name", "url", "key", "model"]
            for field in required_fields:
                if field not in data or not data[field]:
                    self.send_error_response(400, f"Missing required field: {field}")
                    return

            # 检查是否已存在同名模型
            for model in config.get("models", []):
                if model.get("name") == data["name"]:
                    self.send_error_response(400, f"Model '{data['name']}' already exists")
                    return

            # 构建新模型配置
            new_model = {
                "name": data["name"],
                "url": data["url"],
                "key": data["key"],
                "model": data["model"],
                "score": data.get("score", 80),
                "limit_count": data.get("limit_count", 0),
                "limit_token": data.get("limit_token", 0),
                "switchon": data.get("switchon", True)
            }

            # 添加到配置
            if "models" not in config:
                config["models"] = []
            config["models"].append(new_model)

            # 保存配置
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, ensure_ascii=False, indent=2)

            # 重新加载配置以更新 model_cycle
            load_config()

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"success": True, "model": new_model}, ensure_ascii=False).encode("utf-8"))
        except json.JSONDecodeError:
            self.send_error_response(400, "Invalid JSON")
        except Exception as e:
            self.send_error_response(500, f"Error: {str(e)}")

    def handle_admin_delete_model(self):
        """处理删除模型 API"""
        if self.command != "POST":
            self.send_error_response(405, "Method Not Allowed")
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        try:
            data = json.loads(body.decode("utf-8"))
            model_name = data.get("name")

            if not model_name:
                self.send_error_response(400, "Missing name field")
                return

            # 查找并删除模型
            models = config.get("models", [])
            for i, model in enumerate(models):
                if model.get("name") == model_name:
                    models.pop(i)
                    # 保存配置
                    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                        json.dump(config, f, ensure_ascii=False, indent=2)
                    # 重新加载配置
                    load_config()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": True}, ensure_ascii=False).encode("utf-8"))
                    return

            self.send_error_response(404, f"Model '{model_name}' not found")
        except json.JSONDecodeError:
            self.send_error_response(400, "Invalid JSON")
        except Exception as e:
            self.send_error_response(500, f"Error: {str(e)}")

    def handle_admin_edit_model(self):
        """处理编辑模型 API"""
        if self.command != "POST":
            self.send_error_response(405, "Method Not Allowed")
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        try:
            data = json.loads(body.decode("utf-8"))
            original_name = data.get("original_name")
            new_name = data.get("name")

            if not original_name or not new_name:
                self.send_error_response(400, "Missing original_name or name field")
                return

            # 查找模型
            models = config.get("models", [])
            model_index = -1
            for i, model in enumerate(models):
                if model.get("name") == original_name:
                    model_index = i
                    break

            if model_index == -1:
                self.send_error_response(404, f"Model '{original_name}' not found")
                return

            # 如果名称改变了，检查新名称是否已存在
            if new_name != original_name:
                for model in models:
                    if model.get("name") == new_name:
                        self.send_error_response(400, f"Model '{new_name}' already exists")
                        return

            # 更新模型配置
            models[model_index]["name"] = new_name
            models[model_index]["url"] = data.get("url", models[model_index].get("url"))
            models[model_index]["key"] = data.get("key", models[model_index].get("key"))
            models[model_index]["model"] = data.get("model", models[model_index].get("model"))
            models[model_index]["score"] = data.get("score", 80)
            models[model_index]["limit_count"] = data.get("limit_count", 0)
            models[model_index]["limit_token"] = data.get("limit_token", 0)
            models[model_index]["switchon"] = data.get("switchon", True)

            # 保存配置
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, ensure_ascii=False, indent=2)

            # 重新加载配置
            load_config()

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"success": True}, ensure_ascii=False).encode("utf-8"))
        except json.JSONDecodeError:
            self.send_error_response(400, "Invalid JSON")
        except Exception as e:
            self.send_error_response(500, f"Error: {str(e)}")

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
            display: flex;
            align-items: center;
            gap: 10px;
            flex-wrap: wrap;
        }
        .model-actions {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            margin-left: 10px;
        }
        .model-actions .edit-btn,
        .model-actions .delete-btn {
            width: 32px;
            height: 32px;
            font-size: 16px;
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
            justify-content: flex-end;
            margin-top: 20px;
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
                    <option value="priority">⭐ 专一模式 - 始终使用 score 权重最高的启用模型，优先保障高质量</option>
                </select>
            </div>
            <ul class="model-list" id="modelList">
                <li style="text-align: center; padding: 40px; color: #999;">加载中...</li>
            </ul>
            <div class="btn-container">
                <button class="add-model-btn" onclick="showAddModal()">➕ 添加新模型</button>
                <button class="refresh-btn" onclick="loadModels()">🔄 刷新数据</button>
                <div class="log-section-small">
                    <span class="log-label-small">📝 记录日志(interaction_log.jsonl)</span>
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
                    <div class="form-group">
                        <label for="modelName">模型名称 *</label>
                        <input type="text" id="modelName" name="name" required placeholder="例如：Qwen3.5-27B">
                        <div class="hint">用于标识模型的名称</div>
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
                        <label for="modelModel">模型标识 *</label>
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
                    <div class="form-group" style="display: flex; align-items: center; justify-content: space-between;">
                        <div>
                            <label for="modelSwitchon" style="font-weight: 600; color: #333;">启用模型</label>
                            <div class="hint" style="margin-top: 4px;">启用后可参与请求轮询</div>
                        </div>
                        <label class="toggle-switch" style="margin: 0;">
                            <input type="checkbox" id="modelSwitchon" name="switchon" checked>
                            <span class="toggle-slider"></span>
                        </label>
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
                    <div class="form-group">
                        <label for="editModelName">模型名称 *</label>
                        <input type="text" id="editModelName" name="name" required placeholder="例如：Qwen3.5-27B">
                        <div class="hint">用于标识模型的名称</div>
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
                        <label for="editModelModel">模型标识 *</label>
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
                    <div class="form-group" style="display: flex; align-items: center; justify-content: space-between;">
                        <div>
                            <label for="editModelSwitchon" style="font-weight: 600; color: #333;">启用模型</label>
                            <div class="hint" style="margin-top: 4px;">启用后可参与请求轮询</div>
                        </div>
                        <label class="toggle-switch" style="margin: 0;">
                            <input type="checkbox" id="editModelSwitchon" name="switchon">
                            <span class="toggle-slider"></span>
                        </label>
                    </div>
                    <div class="modal-footer">
                        <button type="button" class="btn-cancel" onclick="closeEditModal()">取消</button>
                        <button type="submit" class="btn-submit">保存</button>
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
            // 获取完整模型配置（包含 API Key）
            const encodedName = encodeURIComponent(modelName);
            fetch("/admin/model_config/" + encodedName)
                .then(res => res.json())
                .then(data => {
                    if (data.success && data.model) {
                        const model = data.model;
                        document.getElementById("editOriginalName").value = model.name;
                        document.getElementById("editModelName").value = model.name;
                        document.getElementById("editModelUrl").value = model.url;
                        document.getElementById("editModelKey").value = model.key;
                        document.getElementById("editModelModel").value = model.model;
                        document.getElementById("editModelScore").value = model.score || 80;
                        document.getElementById("editModelLimitCount").value = model.limit_count || 0;
                        document.getElementById("editModelLimitToken").value = model.limit_token || 0;
                        document.getElementById("editModelSwitchon").checked = model.switchon;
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
        }

        function addModel(event) {
            event.preventDefault();

            const formData = {
                name: document.getElementById("modelName").value,
                url: document.getElementById("modelUrl").value,
                key: document.getElementById("modelKey").value,
                model: document.getElementById("modelModel").value,
                score: parseInt(document.getElementById("modelScore").value) || 80,
                limit_count: parseInt(document.getElementById("modelLimitCount").value) || 0,
                limit_token: parseInt(document.getElementById("modelLimitToken").value) || 0,
                switchon: document.getElementById("modelSwitchon").checked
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
                    updateModeSelect(data.mode);
                    updateLogToggle(data.log_enabled);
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
                if (data.success) {
                    // 日志开关切换成功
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

            // 格式化数字：大于 1 亿用 M，大于 10 万用 K
            function formatNumber(num) {
                if (num >= 100000000) {
                    return (num / 100000000).toFixed(2) + "M";
                } else if (num >= 100000) {
                    return (num / 1000).toFixed(2) + "K";
                }
                return num.toString();
            }

            list.innerHTML = models.map(model => {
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
                <li class="model-item">
                    <div class="model-info">
                        <div class="model-name">
                            <span class="status-indicator ${model.enabled ? "status-enabled" : "status-disabled"}"></span>
                            ${escapeHtml(model.name)}
                            <div class="model-actions">
                                <button class="edit-btn" onclick="showEditModal(\'${escapeHtml(model.name)}\')" title="编辑模型">
                                    ✏️
                                </button>
                                <button class="delete-btn" onclick="deleteModel(\'${escapeHtml(model.name)}\')" title="删除模型">
                                    🗑️
                                </button>
                            </div>
                        </div>
                        <div class="model-details">
                            <span>📦 ${escapeHtml(model.model)}</span>
                            <span>🔗 ${escapeUrl(model.url)}</span>
                            <span>⭐ 权重：${model.score || 0}</span>
                        </div>
                        <div class="model-details" style="margin-top: 8px;">
                            <span class="usage-badge ${countClass}">📊 调用：${countText}</span>
                            <span class="usage-badge ${tokenClass}">🔥 Token：${tokenText}</span>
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
                if (data.success) {
                    loadModels();
                } else {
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
                url: document.getElementById("editModelUrl").value,
                key: document.getElementById("editModelKey").value,
                model: document.getElementById("editModelModel").value,
                score: parseInt(document.getElementById("editModelScore").value) || 80,
                limit_count: parseInt(document.getElementById("editModelLimitCount").value) || 0,
                limit_token: parseInt(document.getElementById("editModelLimitToken").value) || 0,
                switchon: document.getElementById("editModelSwitchon").checked
            };

            fetch("/admin/edit_model", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(formData)
            })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    alert("模型信息已更新！");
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

                        # 逐块读取并转发，同时收集所有 chunk 用于日志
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

                        # 解析流式响应，提取 usage 信息并合并成完整 JSON
                        full_response = b"".join(chunks).decode("utf-8", errors="ignore")
                        prompt_tokens = 0
                        completion_tokens = 0
                        total_tokens = 0
                        merged_content = ""
                        merged_reasoning_content = ""
                        merged_tool_calls = {}  # 按 index 存储工具调用
                        last_chunk_data = None
                        finish_reason = "stop"

                        # 解析 SSE 格式的数据行
                        try:
                            for line in full_response.split("\n"):
                                line = line.strip()
                                if line.startswith("data: "):
                                    data_str = line[6:]
                                    if data_str == "[DONE]":
                                        continue
                                    try:
                                        data = json.loads(data_str)
                                        last_chunk_data = data
                                        # 累加 usage 信息（通常在最后一个 chunk 中）
                                        if "usage" in data and data["usage"]:
                                            usage = data["usage"]
                                            prompt_tokens = usage.get("prompt_tokens", 0)
                                            completion_tokens = usage.get("completion_tokens", 0)
                                            total_tokens = usage.get("total_tokens", 0)
                                        # 合并内容
                                        if "choices" in data and len(data["choices"]) > 0:
                                            choice = data["choices"][0]
                                            delta = choice.get("delta", {})
                                            
                                            # 合并 content
                                            if delta.get("content"):
                                                merged_content += delta["content"]
                                            
                                            # 合并 reasoning_content
                                            if delta.get("reasoning_content"):
                                                merged_reasoning_content += delta["reasoning_content"]
                                            
                                            # 合并 tool_calls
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
                                            
                                            # 获取 finish_reason
                                            if choice.get("finish_reason"):
                                                finish_reason = choice["finish_reason"]
                                    except json.JSONDecodeError:
                                        continue
                        except Exception as e:
                            print(f"解析流式响应失败：{e}")

                        # 构建合并后的完整响应对象
                        merged_response = {"streamed": True}
                        if last_chunk_data:
                            merged_response["id"] = last_chunk_data.get("id", "")
                            merged_response["object"] = "chat.completion"
                            merged_response["created"] = last_chunk_data.get("created", 0)
                            merged_response["model"] = last_chunk_data.get("model", "")
                            
                            # 构建 message
                            message = {
                                "role": "assistant",
                                "content": merged_content
                            }
                            if merged_reasoning_content:
                                message["reasoning_content"] = merged_reasoning_content
                            
                            # 添加工具调用
                            if merged_tool_calls:
                                message["tool_calls"] = [
                                    {
                                        "id": tc["id"],
                                        "type": tc["type"],
                                        "function": {
                                            "name": tc["function"]["name"],
                                            "arguments": tc["function"]["arguments"]
                                        }
                                    }
                                    for tc in merged_tool_calls.values()
                                ]
                            
                            merged_response["choices"] = [{
                                "index": 0,
                                "message": message,
                                "finish_reason": finish_reason
                            }]
                            merged_response["usage"] = {
                                "prompt_tokens": prompt_tokens,
                                "completion_tokens": completion_tokens,
                                "total_tokens": total_tokens
                            }

                        # 保存 token 统计
                        save_token_stats(model_config.get("name", "unknown"), prompt_tokens, completion_tokens, total_tokens)

                        # 记录日志
                        log_interaction(
                            forward_request if client_request else {"method": method},
                            merged_response,
                            model_config,
                            response.status,
                            prompt_tokens,
                            completion_tokens,
                            total_tokens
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
                        prompt_tokens = 0
                        completion_tokens = 0
                        total_tokens = 0
                        try:
                            response_data = json.loads(response_body.decode("utf-8"))
                            # 提取 token 使用情况
                            usage = response_data.get("usage", {})
                            if usage:
                                prompt_tokens = usage.get("prompt_tokens", 0)
                                completion_tokens = usage.get("completion_tokens", 0)
                                total_tokens = usage.get("total_tokens", 0)
                        except:
                            response_data = {"raw": response_body.decode("utf-8", errors="ignore")}

                        # 保存 token 统计
                        save_token_stats(model_config.get("name", "unknown"), prompt_tokens, completion_tokens, total_tokens)

                        # 记录交互信息
                        log_data = forward_request if method == "POST" and client_request else {"method": method}
                        log_interaction(log_data, response_data, model_config, response.status, prompt_tokens, completion_tokens, total_tokens)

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
  -H "Authorization: Bearer cc-1234567890" \
  -d '{
  "model": "all",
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

curl http://192.168.1.18:9999/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer cc-1234567890" \
  -d '{
  "model": "all",
  "messages": [
    {
      "role": "user",
      "content": "你好"
    }
  ],
  "stream": false,
  "reasoning": {
    "enabled": false
  }
}'
'''