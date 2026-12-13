#!/usr/bin/env python3
"""SSH 助手：上传脚本到 Nano 并执行。
用法: python ssh_run.py <本地脚本> [远程命令...]
"""
import os
import sys
import paramiko

# 凭证从环境变量读取，不在代码中保存密码
HOST = os.environ.get("NANO_HOST", "192.168.58.165")
USER = os.environ.get("NANO_USER", "nano")
PWD = os.environ.get("NANO_PWD")
if not PWD:
    raise SystemExit("请先设置环境变量 NANO_PWD（Nano SSH 密码），例如: set NANO_PWD=你的密码")

def main():
    local = sys.argv[1] if len(sys.argv) > 1 else None
    if local == "--":
        local = None
    remote_cmds = sys.argv[2:] if len(sys.argv) > 2 else []
    if local is None and len(sys.argv) > 1 and sys.argv[1] == "--":
        remote_cmds = sys.argv[2:]
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    print(f"[SSH] connecting {USER}@{HOST} ...", flush=True)
    cli.connect(HOST, username=USER, password=PWD, timeout=10)
    if local:
        sftp = cli.open_sftp()
        remote = f"/tmp/{local.split('/')[-1].split(chr(92))[-1]}"
        sftp.put(local, remote)
        sftp.close()
        print(f"[SSH] uploaded -> {remote}", flush=True)
    for cmd in remote_cmds:
        print(f"\n[SSH] $ {cmd}", flush=True)
        stdin, stdout, stderr = cli.exec_command(cmd, timeout=60, get_pty=True)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        if out: print(out)
        if err: print("[stderr]", err)
    cli.close()

if __name__ == "__main__":
    main()
