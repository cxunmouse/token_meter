"""
统计管理模块
"""

import json
import os
from datetime import datetime

LOG_FILE = "interaction_log.jsonl"
STATS_DIR = "stats"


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


def save_token_stats(model_name, prompt_tokens, completion_tokens, total_tokens, error_type=None):
    """保存模型 token 消耗统计和错误统计
    
    Args:
        model_name: 模型名称
        prompt_tokens: 输入 token 数
        completion_tokens: 输出 token 数
        total_tokens: 总 token 数
        error_type: 错误类型 (None, "non_200", "exception")
    """
    try:
        os.makedirs(STATS_DIR, exist_ok=True)
        stats_file = get_stats_filename()

        stats = {}
        if os.path.exists(stats_file):
            with open(stats_file, "r", encoding="utf-8") as f:
                stats = json.load(f)

        if model_name not in stats:
            stats[model_name] = {
                "count": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "error_count": 0,  # 非 200 状态码次数
                "exception_count": 0  # 异常次数
            }

        if error_type is None:
            stats[model_name]["count"] += 1
            stats[model_name]["prompt_tokens"] += prompt_tokens
            stats[model_name]["completion_tokens"] += completion_tokens
            stats[model_name]["total_tokens"] += total_tokens
        elif error_type == "non_200":
            stats[model_name]["error_count"] += 1
        elif error_type == "exception":
            stats[model_name]["exception_count"] += 1

        with open(stats_file, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存统计失败：{e}")


def log_interaction(request_data, response_data, model_config, status_code, prompt_tokens=0, completion_tokens=0, total_tokens=0, log_enabled=True):
    """记录与模型的交互信息"""
    if not log_enabled:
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
