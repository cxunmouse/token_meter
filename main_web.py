#!/usr/bin/env python3
"""
Token Meter - HTTP 代理服务器，用于转发聊天完成请求到多个 AI 模型后端
"""

import argparse
import json
import logging
import os
import socket
import subprocess
import sys
import time
from datetime import datetime

from http.server import ThreadingHTTPServer

from src import ConfigManager, TokenMeterHandler

LOG_FILE = "log.log"
PID_FILE = "token_meter.pid"


def is_server_running(port):
    """检查服务器是否已在指定端口运行"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1)
        result = sock.connect_ex(('127.0.0.1', port))
        sock.close()
        return result == 0
    except:
        return False


def get_running_pid():
    """获取已运行进程的 PID"""
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, 'r') as f:
                pid = int(f.read().strip())
                return pid
        except:
            pass
    return None


def save_pid(pid):
    """保存当前进程 PID"""
    with open(PID_FILE, 'w') as f:
        f.write(str(pid))


def cleanup_pid():
    """清理 PID 文件"""
    if os.path.exists(PID_FILE):
        try:
            os.remove(PID_FILE)
        except:
            pass


# 全局变量：标记是否是后台模式
IS_DAEMON_MODE = False

def setup_logging(daemon_mode=False):
    """设置日志"""
    global IS_DAEMON_MODE
    IS_DAEMON_MODE = daemon_mode
    
    # 创建日志处理器
    handlers = [
        logging.FileHandler(LOG_FILE, encoding="utf-8"),  # 始终保存到文件
    ]
    
    # 前台运行时同时输出到控制台
    if not daemon_mode:
        handlers.append(logging.StreamHandler())
    
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers
    )
    
    if daemon_mode:
        return True
    return False


def log_message(message):
    """输出日志消息"""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if logging.root.handlers:
        logging.info(message)
    else:
        print(f"{timestamp} - {message}")


def stop_daemon():
    """停止后台运行的服务"""
    pid = get_running_pid()
    if pid:
        try:
            if os.name == 'nt':
                # Windows 上使用 taskkill
                import subprocess
                result = subprocess.run(['taskkill', '/F', '/PID', str(pid)], 
                                        capture_output=True, text=True)
                if result.returncode == 0:
                    cleanup_pid()
                    print("Token Meter 已停止")
                    return True
                else:
                    # 进程可能已不存在
                    if "没有找到" in result.stderr or "not found" in result.stderr.lower():
                        cleanup_pid()
                        print("Token Meter 未在运行")
                    else:
                        print(f"停止失败：{result.stderr}")
            else:
                # Linux/Unix 使用 kill
                os.kill(pid, 9)
                cleanup_pid()
                print("Token Meter 已停止")
                return True
        except ProcessLookupError:
            cleanup_pid()
            print("Token Meter 未在运行")
        except Exception as e:
            print(f"停止失败：{e}")
    else:
        print("Token Meter 未在运行 (未找到 PID 文件)")
    return False


def run_daemon(port, allow_external=False):
    """在后台运行服务"""
    # 先检查是否已运行
    bind_addr = "0.0.0.0" if allow_external else "127.0.0.1"
    if is_server_running(port):
        print(f"Token Meter 已在端口 {port} 运行中")
        pid = get_running_pid()
        if pid:
            print(f"进程 PID: {pid}")
        return
    
    script_dir = os.path.dirname(os.path.abspath(__file__))
    python_cmd = sys.executable
    script_path = os.path.join(script_dir, "main_web.py")
    log_path = os.path.join(script_dir, LOG_FILE)

    # 构建后台启动命令
    cmd_args = [python_cmd, script_path, '--running']
    if allow_external:
        cmd_args.append('--host')

    # 根据操作系统选择后台运行方式
    if os.name == 'nt':  # Windows
        # Windows 上使用 DETACHED_PROCESS 标志
        DETACHED_PROCESS = 0x00000008
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        subprocess.Popen(
            cmd_args,
            cwd=script_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
            startupinfo=startupinfo
        )
    else:  # Linux/Unix
        # 使用 nohup 在 Linux 上后台运行
        with open(log_path, 'a', encoding='utf-8') as log_file:
            subprocess.Popen(
                cmd_args,
                cwd=script_dir,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True
            )
    
    # 等待一小会儿让服务启动
    time.sleep(1)

    # 检查是否启动成功
    if is_server_running(port):
        print(f"Token Meter 已在后台启动 (端口 {port})")
        print(f"日志文件：{log_path}")
        pid = get_running_pid()
        if bind_addr == "0.0.0.0":
            print(f"绑定地址：0.0.0.0 (允许外部访问)")
        else:
            print(f"绑定地址：127.0.0.1 (仅本地访问)")
        if os.name == 'nt':
            print(f"停止服务：python main_web.py -s 或 taskkill /F /PID {pid}")
        else:
            print(f"停止服务：python main_web.py -s 或 kill -9 {pid}")
    else:
        print(f"Token Meter 启动失败，请检查日志：{log_path}")


def main():
    parser = argparse.ArgumentParser(description="Token Meter - HTTP 代理服务器")
    parser.add_argument("-d", "--daemon", action="store_true", help="后台模式运行")
    parser.add_argument("-s", "--stop", action="store_true", help="停止后台服务")
    parser.add_argument("--host", action="store_true", help="绑定到 0.0.0.0 (允许外部访问)，默认绑定 127.0.0.1")
    parser.add_argument("--running", action="store_true", help=argparse.SUPPRESS)  # 内部使用，表示正在后台运行
    args = parser.parse_args()

    # 停止服务
    if args.stop:
        stop_daemon()
        return

    # 如果是后台启动的进程
    if args.running:
        daemon_mode = True
        setup_logging(True)
    elif args.daemon:
        # 启动后台进程
        config_manager = None
        try:
            config_manager = ConfigManager()
            port = config_manager.get_listen_port()
        except:
            port = 9999
        run_daemon(port, args.host)
        return
    else:
        daemon_mode = False
        setup_logging(False)  # 前台运行也要设置日志

    config_manager = None

    try:
        config_manager = ConfigManager()
    except FileNotFoundError:
        log_message("错误：配置文件 config.json 不存在")
        return
    except json.JSONDecodeError:
        log_message("错误：配置文件 config.json 格式不正确")
        return

    port = config_manager.get_listen_port()

    # 确定绑定地址
    bind_address = "0.0.0.0" if args.host else "127.0.0.1"

    # 检查是否已运行
    if is_server_running(port):
        log_message(f"错误：端口 {port} 已被占用，Token Meter 可能已在运行")
        pid = get_running_pid()
        if pid:
            log_message(f"已运行进程 PID: {pid}")
        return

    # 将 config_manager 注入到 handler
    TokenMeterHandler.config_manager = config_manager

    server = ThreadingHTTPServer((bind_address, port), TokenMeterHandler)

    # 保存 PID
    save_pid(os.getpid())

    hostname = socket.gethostname()
    ips = socket.gethostbyname_ex(hostname)[2]

    log_message("Token Meter 启动成功")
    log_message("===== 使用配置 =====")
    log_message("在其他工具中配置以下信息以使用本服务：")
    if args.host:
        for ip in ips:
            log_message(f"  - url: http://{ip}:{port}/v1")
    else:
        log_message(f"  - url: http://127.0.0.1:{port}/v1")
    log_message(f"  - key: {config_manager.get_auth_keys()[0] if config_manager.get_auth_keys() else '无'}")
    log_message(f"  - model: all")
    log_message("")
    log_message("===== 管理页面 =====")
    if args.host:
        for ip in ips:
            log_message(f"浏览器访问：http://{ip}:{port}/admin")
    else:
        log_message(f"浏览器访问：http://127.0.0.1:{port}/admin")
    log_message("")

    if daemon_mode:
        log_message(f"后台模式运行中，日志保存到 {LOG_FILE}")
        log_message(f"停止服务：python main_web.py -s")
    else:
        log_message("按 Ctrl+C 停止服务")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log_message("\n正在关闭服务器...")
        server.shutdown()
        log_message("服务器已关闭")
    finally:
        cleanup_pid()


if __name__ == "__main__":
    main()
