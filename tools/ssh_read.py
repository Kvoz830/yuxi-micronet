#!/usr/bin/env python3
"""读取 Nano 上的文件内容。"""
import os
import sys
import paramiko

HOST = os.environ.get("NANO_HOST", "192.168.58.165")
USER = os.environ.get("NANO_USER", "nano")
PWD = os.environ.get("NANO_PWD")
if not PWD:
    raise SystemExit("请先设置环境变量 NANO_PWD（Nano SSH 密码），例如: set NANO_PWD=你的密码")

def main():
    path = sys.argv[1]
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(HOST, username=USER, password=PWD, timeout=10)
    cmd = f"cat {path}"
    stdin, stdout, stderr = cli.exec_command(cmd, timeout=30)
    out = stdout.read().decode("utf-8", errors="replace")
    err = stderr.read().decode("utf-8", errors="replace")
    sys.stdout.write(out)
    if err:
        sys.stderr.write("\n[stderr] " + err)
    cli.close()

if __name__ == "__main__":
    main()
