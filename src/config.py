"""
配置管理模块
"""

import json
from itertools import cycle

from .stats import load_stats

CONFIG_FILE = "config.json"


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
        if mode in ["round", "priority", "top2_round", "top3_round"]:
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
        """获取授权密钥列表（用于 API 访问）"""
        return self.config.get("auth_keys", [])

    def get_admin_key(self):
        """获取管理后台密钥（用于 admin 页面登录）"""
        return self.config.get("admin_key", "")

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
                print(f"模型 {model_name} 今日调用次数已达上限 ({current_usage.get('count', 0)}/{limit_count})，跳过")
                continue

            if limit_token and limit_token > 0 and current_usage.get("total_tokens", 0) >= limit_token:
                print(f"模型 {model_name} 今日 token 消耗已达上限 ({current_usage.get('total_tokens', 0)}/{limit_token})，跳过")
                continue

            available_models.append((index, model, current_usage))

        if not available_models:
            print("所有模型今日调用次数均已达上限或全部未启用")
            return None

        if self.get_mode() == "priority":
            best_model = max(available_models, key=lambda x: x[1].get("score", 0))
            index, model, current_usage = best_model
            self._print_model_status(model, current_usage)
            return model
        elif self.get_mode() == "top2_round":
            # 高分轮流 A：取分数最高的两个可用模型轮流调用
            available_models_sorted = sorted(available_models, key=lambda x: x[1].get("score", 0), reverse=True)
            top2_models = available_models_sorted[:2]

            # 初始化或更新 top2 轮询索引
            if not hasattr(self, '_top2_index'):
                self._top2_index = 0
                self._top2_model_names_cache = []
            
            # 检查模型列表是否变化（通过模型名称比较）
            current_model_names = [m[0] for m in top2_models]
            if self._top2_model_names_cache != current_model_names:
                # 如果 top2 模型列表发生变化，重置索引
                self._top2_index = 0
            self._top2_model_names_cache = current_model_names

            # 从 top2 中轮流选择一个
            selected = top2_models[self._top2_index % len(top2_models)]
            self._top2_index += 1

            index, model, current_usage = selected
            print(f"高分轮流 A [Top{self._top2_index % len(top2_models) + 1}/2] 使用模型 {model.get('name', 'unknown')} (score={model.get('score', 0)})")
            return model
        elif self.get_mode() == "top3_round":
            # 高分轮流 B：取分数最高的三个可用模型轮流调用
            available_models_sorted = sorted(available_models, key=lambda x: x[1].get("score", 0), reverse=True)
            top3_models = available_models_sorted[:3]

            # 初始化或更新 top3 轮询索引
            if not hasattr(self, '_top3_index'):
                self._top3_index = 0
                self._top3_model_names_cache = []
            
            # 检查模型列表是否变化（通过模型名称比较）
            current_model_names = [m[0] for m in top3_models]
            if self._top3_model_names_cache != current_model_names:
                # 如果 top3 模型列表发生变化，重置索引
                self._top3_index = 0
            self._top3_model_names_cache = current_model_names

            # 从 top3 中轮流选择一个
            selected = top3_models[self._top3_index % len(top3_models)]
            self._top3_index += 1

            index, model, current_usage = selected
            print(f"高分轮流 B [Top{self._top3_index % len(top3_models) + 1}/3] 使用模型 {model.get('name', 'unknown')} (score={model.get('score', 0)})")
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
                    print(f"模型 {model_name} 今日调用次数已达上限 ({current_usage}/{limit_count})，跳过")
                    tried_count += 1
                    continue

                return model

        print("所有模型今日调用次数均已达上限或全部未启用")
        return None

    def _print_model_status(self, model, current_usage):
        """打印模型状态信息"""
        limit_count = model.get("limit_count")
        limit_token = model.get("limit_token")
        count_str = f"{current_usage.get('count', 0)}/{limit_count if limit_count else '∞'}"
        token_str = f"{current_usage.get('total_tokens', 0)}/{limit_token if limit_token else '∞'}"
        print(f"使用模型 {model.get('name', 'unknown')} (score={model.get('score', 0)}, count={count_str}, tokens={token_str})")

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
            "limit_trigger": model_data.get("limit_trigger", ""),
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
            "limit_trigger": new_data.get("limit_trigger", ""),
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
                    "limit_trigger": model.get("limit_trigger", ""),
                    "switchon": model.get("switchon", True)
                }
        return None

    def update_model_limit_count(self, model_name, new_limit_count):
        """更新模型的次数上限"""
        for model in self.config.get("models", []):
            if model.get("name") == model_name:
                model["limit_count"] = new_limit_count
                self.save_config()
                print(f"[配置更新] 模型 {model_name} 的 limit_count 已更新为 {new_limit_count}")
                return True
        return False
