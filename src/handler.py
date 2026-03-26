"""
HTTP 请求处理模块
"""

import json
import logging
import http.client
import os
import time
import urllib.parse

from http.server import BaseHTTPRequestHandler

from .admin import AdminHandler
from .stats import load_stats, save_token_stats, log_interaction

logger = logging.getLogger(__name__)

# 获取 admin.html 模板文件路径
ADMIN_HTML_PATH = os.path.join(os.path.dirname(__file__), "admin.html")
ADMIN_HTML_TEMPLATE = None


def get_admin_html_template():
    """获取管理页面 HTML 模板"""
    global ADMIN_HTML_TEMPLATE
    if ADMIN_HTML_TEMPLATE is None:
        with open(ADMIN_HTML_PATH, "r", encoding="utf-8") as f:
            ADMIN_HTML_TEMPLATE = f.read()
    return ADMIN_HTML_TEMPLATE


class TokenMeterHandler(BaseHTTPRequestHandler):
    """HTTP 请求处理器"""

    def setup(self):
        super().setup()
        # config_manager 将在外部设置
        self.admin_handler = AdminHandler(self, self.config_manager)

    def log_message(self, format, *args):
        logger.info("[%s] %s", self.log_date_time_string(), format % args)

    def log_request(self, code='-', size='-'):
        if self.path == "/admin/status":
            return
        logger.info("[%s] %s %s %s", self.log_date_time_string(), self.command, self.path, code)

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
        if token in self.config_manager.get_auth_keys():
            return True, None
        return False, "invalid"

    def do_POST(self):
        if self.admin_handler.handle_request(self.path, "POST"):
            return
        if self.path == "/admin/test_model":
            self.handle_test_model_request()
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
        self.wfile.write(get_admin_html_template().encode("utf-8"))

    def handle_admin_status(self):
        models = self.config_manager.get_models()
        stats = load_stats()
        status_data = []

        for model in models:
            model_name = model.get("name", "unknown")
            enabled = self.config_manager.get_model_enabled(model_name)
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
                "mode": self.config_manager.get_mode(),
                "log_enabled": self.config_manager.is_log_enabled()
            }, ensure_ascii=False).encode("utf-8"))
        except (ConnectionAbortedError, BrokenPipeError):
            pass

    def handle_meter_request(self, method):
        # 颜色代码定义（仅用于非后台模式）
        COLOR_GREEN = "\033[92m"
        COLOR_YELLOW = "\033[93m"
        COLOR_RED = "\033[91m"
        COLOR_PURPLE = "\033[95m"
        COLOR_RESET = "\033[0m"

        # 检查是否启用了日志文件（后台模式）
        is_daemon = logging.root.handlers and isinstance(logging.root.handlers[0], logging.FileHandler)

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
        last_response_body = None
        last_status = None
        retry_count = 0
        start_time = time.time()
        max_retries = 3  # 最大重试次数

        # 检查是否是 custom|modelname 格式
        custom_model_name = None
        if client_request and client_request.get("model", "").startswith("custom|"):
            custom_model_name = client_request.get("model")[7:]  # 移除 "custom|" 前缀
            forward_request["model"] = custom_model_name

        while retry_count < max_retries:
            # 如果是 custom 模式，获取指定模型配置
            if custom_model_name:
                model_config = self.config_manager.get_model_config(custom_model_name)
                if not model_config:
                    self.send_error_response(404, f"Model '{custom_model_name}' not found")
                    msg = f"[访问失败] 模型 '{custom_model_name}' 不存在"
                    if is_daemon:
                        logger.error(msg)
                    else:
                        print(f"{COLOR_RED}{msg}{COLOR_RESET}")
                    return
            else:
                model_config = self.config_manager.get_next_model()
                if not model_config:
                    self.send_error_response(502 if last_error else 503,
                                             f"All models failed: {last_error}" if last_error else "No models configured")
                    msg = "[访问失败] 无可用模型"
                    if is_daemon:
                        logger.error(msg)
                    else:
                        print(f"{COLOR_RED}{msg}{COLOR_RESET}")
                    return

            msg = f"[访问开始] 模型 {model_config.get('platform', 'unknown')}.{model_config['name']} {'流式' if stream_mode else '非流式'} [{retry_count}]"
            if is_daemon:
                logger.info(msg)
            else:
                print(f"{COLOR_PURPLE}{msg}{COLOR_RESET}")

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
                    msg = f"[访问结束] 模型 {model_config.get('platform', 'unknown')}.{model_config['name']} 成功 {elapsed:.2f}s"
                    if is_daemon:
                        logger.info(msg)
                    else:
                        print(f"{COLOR_GREEN}{msg}{COLOR_RESET}")
                    return
                else:
                    last_status = response.status
                    response_body = response.read().decode('utf-8', errors='ignore')
                    last_response_body = response_body
                    elapsed = time.time() - start_time
                    msg = f"[访问异常] 模型 {model_config.get('platform', 'unknown')}.{model_config['name']} 返回错误：{response.status}{response_body} {elapsed:.2f}s"
                    if is_daemon:
                        logger.error(msg)
                    else:
                        print(f"{COLOR_RED}{msg}{COLOR_RESET}")
                    conn.close()
                    retry_count += 1

            except Exception as e:
                last_status = 502
                last_error = str(e)
                last_response_body = f"Request failed: {e}"
                elapsed = time.time() - start_time
                msg = f"[访问异常] 模型 {model_config.get('platform', 'unknown')}.{model_config['name']} 请求失败：{e} {elapsed:.2f}s"
                if is_daemon:
                    logger.error(msg)
                else:
                    print(f"{COLOR_RED}{msg}{COLOR_RESET}")
                conn.close()
                retry_count += 1

        # 重试 3 次后失败，将错误透传给用户
        elapsed = time.time() - start_time
        msg = f"[最终失败] 重试{max_retries}次后仍失败：{last_error or f'Status {last_status}'} {elapsed:.2f}s"
        if is_daemon:
            logger.error(msg)
        else:
            print(f"{COLOR_RED}{msg}{COLOR_RESET}")

        # 透传错误响应 - 返回原始后端响应体
        self.send_response(last_status or 502)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        
        # 如果有原始响应体，直接返回；否则返回错误信息
        if last_response_body:
            # 尝试解析并返回原始错误格式
            self.wfile.write(last_response_body.encode('utf-8') if isinstance(last_response_body, str) else last_response_body)
        else:
            error_response = json.dumps({
                "error": {
                    "message": last_error or "Unknown error",
                    "type": "api_error",
                    "last_status": last_status
                }
            }, ensure_ascii=False).encode("utf-8")
            self.wfile.write(error_response)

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
            logger.warning("流式传输中断：%s", stream_err)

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
                       prompt_tokens, completion_tokens, total_tokens, self.config_manager.is_log_enabled())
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
                       prompt_tokens, completion_tokens, total_tokens, self.config_manager.is_log_enabled())

        self.send_response(response.status)
        for header, value in response.getheaders():
            if header.lower() not in ["transfer-encoding", "connection"]:
                self.send_header(header, value)
        self.end_headers()
        self.wfile.write(response_body)

    def handle_test_model_request(self):
        """处理测试模型请求 - 使用流式调用"""
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        try:
            data = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            self.send_error_response(400, "Invalid JSON")
            return

        model_name = data.get("model_name")
        prompt = data.get("prompt", "你好，请介绍一下你自己。")

        model_config = self.config_manager.get_model_config(model_name)
        if not model_config:
            self.send_error_response(404, f"Model '{model_name}' not found")
            return

        # 构建测试请求
        test_request = {
            "model": model_config["model"],
            "messages": [{"role": "user", "content": prompt}],
            "stream": True
        }

        # 发送请求到模型后端
        parsed_url = urllib.parse.urlparse(model_config["url"])
        host = parsed_url.hostname
        port = parsed_url.port or (443 if parsed_url.scheme == "https" else 80)
        base_path = parsed_url.path.rstrip("/")
        backend_path = base_path + "/chat/completions"

        conn = http.client.HTTPSConnection(host, port, timeout=60) if parsed_url.scheme == "https" \
            else http.client.HTTPConnection(host, port, timeout=60)

        try:
            headers = {
                "Authorization": f"Bearer {model_config['key']}",
                "Content-Type": "application/json"
            }

            conn.request("POST", backend_path, body=json.dumps(test_request, ensure_ascii=False).encode("utf-8"), headers=headers)
            response = conn.getresponse()

            if response.status == 200:
                # 转发流式响应
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()

                try:
                    while True:
                        chunk = response.read(8192)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except Exception as stream_err:
                    logger.warning("测试流式传输中断：%s", stream_err)
            else:
                response_body = response.read().decode('utf-8', errors='ignore')
                self.send_error_response(response.status, f"Model returned {response.status}: {response_body}")
        except Exception as e:
            self.send_error_response(502, f"Request failed: {str(e)}")
        finally:
            conn.close()
