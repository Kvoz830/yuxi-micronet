' 余息微网 · FastAPI 态势引擎开机自启脚本（便携版）
' 放在 Windows Startup 文件夹（或任意位置），自动定位脚本所在目录，用户登录后静默启动
' 使用便携版自带 runtime python，隐藏窗口，日志重定向到 server.log
Set fso = CreateObject("Scripting.FileSystemObject")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set WshShell = CreateObject("WScript.Shell")
psCmd = "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command " & _
  """Start-Process -FilePath '" & baseDir & "\runtime\python.exe' " & _
  "-ArgumentList '-m','uvicorn','server.main:app','--host','0.0.0.0','--port','8000' " & _
  "-WorkingDirectory '" & baseDir & "' -WindowStyle Hidden " & _
  "-RedirectStandardOutput '" & baseDir & "\server.log' " & _
  "-RedirectStandardError '" & baseDir & "\server.err.log'"""
WshShell.Run psCmd, 0, False
