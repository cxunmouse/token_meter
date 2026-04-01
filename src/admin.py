"""
管理后台 API 处理模块
"""

import json
import urllib.parse


class AdminHandler:
    """管理 API 处理器"""

    def __init__(self, handler, config_manager):
        self.handler = handler
        self.config_manager = config_manager

    def verify_admin_auth(self):
        """验证管理后台访问授权"""
        admin_key = self.config_manager.get_admin_key()
        # admin_key 为空或不存在时，直接通过验证
        if not admin_key:
            return True, None

        auth_header = self.handler.headers.get("Authorization", "")
        if not auth_header:
            return False, "missing"

        token = auth_header[7:] if auth_header.startswith("Bearer ") else auth_header
        if token == admin_key:
            return True, None
        return False, "invalid"

    def handle_request(self, path, method):
        """路由分发管理请求 - 只处理 /admin/ 路径"""
        # 只处理 /admin/ 开头的请求
        if not path.startswith("/admin/"):
            return False
        
        # 对管理 API 请求进行认证检查
        auth_valid, auth_error = self.verify_admin_auth()
        if not auth_valid:
            self.handler.send_response(401)
            self.handler.send_header("Content-Type", "application/json")
            self.handler.end_headers()
            error_response = json.dumps({"error": "Unauthorized", "reason": auth_error}, ensure_ascii=False)
            self.handler.wfile.write(error_response.encode('utf-8'))
            return True
        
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

            self.config_manager.set_model_enabled(model_name, enabled)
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
            self.config_manager.set_model_enabled(model_name, enabled)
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

            if mode not in ["round", "priority", "top2_round", "top3_round"]:
                self.handler.send_error_response(400, "Invalid mode. Must be 'round', 'priority', 'top2_round' or 'top3_round'")
                return True

            self.config_manager.set_mode(mode)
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

            self.config_manager.set_log_enabled(log_enabled)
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
            success, result = self.config_manager.add_model(data)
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

            if self.config_manager.delete_model(model_name):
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

            if self.config_manager.update_model(original_name, data):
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
        model_config = self.config_manager.get_model_config(model_name)

        if model_config:
            self._send_json_response({"success": True, "model": model_config})
        else:
            self.handler.send_error_response(404, f"Model '{model_name}' not found")
        return True
