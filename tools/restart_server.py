"""重启 uvicorn 服务。"""
import subprocess
import time
import os

# 找占用 8000 端口的进程并 kill
res = subprocess.run(
    ["powershell", "-Command",
     "Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue "
     "| Select-Object -ExpandProperty OwningProcess"],
    capture_output=True, text=True)
pids = [p.strip() for p in res.stdout.splitlines() if p.strip()]
for pid in pids:
    subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
    print(f"killed pid={pid}")

time.sleep(2)

# 启动新服务
proc = subprocess.Popen(
    ["D:\\yuxi-micronet\\.venv\\Scripts\\python.exe",
     "-m", "uvicorn", "server.main:app",
     "--host", "0.0.0.0", "--port", "8000"],
    cwd="D:\\yuxi-micronet",
    creationflags=subprocess.CREATE_NO_WINDOW)
print(f"started pid={proc.pid}")

# 等待服务就绪
import urllib.request
for i in range(15):
    time.sleep(1)
    try:
        urllib.request.urlopen("http://localhost:8000/api/health", timeout=2)
        print(f"service ready after {i+1}s")
        break
    except Exception:
        pass
