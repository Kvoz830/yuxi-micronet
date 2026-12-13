# RescueSense Windows 便携部署

适用环境：Windows 10/11 x64。目标电脑不需要安装 Python。

## 首次启动

1. 完整解压压缩包，不要只复制其中的 `start_server.bat`。
2. 打开 `config.cmd`，把 `RUVIEW_WS_URL` 改成 Jetson Nano 桥接器的实际局域网地址。
3. 双击 `start_server.bat`。
4. 本机浏览器会自动打开 `http://127.0.0.1:8000/`。
5. 同一局域网内的其他电脑访问脚本显示的 `LAN URL`。

## 局域网访问

默认已监听 `0.0.0.0:8000`。如果其他电脑仍无法访问：

1. 确认两台电脑在同一局域网。
2. 右键以管理员身份运行 `enable_firewall.bat`。
3. 确认 `config.cmd` 中的 `PORT` 与访问地址一致。

## Nano 地址

默认值：

```cmd
set "RUVIEW_WS_URL=ws://192.168.58.165:8765"
```

部署到其他网络时，必须替换为实际 Nano 地址。WebSocket 不可达时，页面会保持真实离线状态，不会回退到虚拟数据。

## 全局公网部署

当前包可以直接部署在具有公网 IP 的 Windows 主机，或通过云服务器、反向代理、FRP/Cloudflare Tunnel 暴露 `8000` 端口。

公网开放前必须增加：

- HTTPS/WSS 反向代理
- 访问认证
- 防火墙白名单
- 仅暴露必要端口，不要直接开放 Nano 的 `8765`

不建议把没有认证的 `0.0.0.0:8000` 直接暴露到公网。

## 目录说明

- `runtime/`：内嵌 Python 3.12 和依赖
- `server/`：后端融合服务和真机数据源
- `dashboard/`：前端页面
- `config.cmd`：Nano 地址、监听地址和端口配置
- `start_server.bat`：一键启动
- `enable_firewall.bat`：开放 Windows 入站端口
