# downmusic

一个按来源逐个搜索、交互选择并下载单首音乐的命令行工具。支持 Python 3.11 及以上版本。

## 安装

在项目目录创建并启用虚拟环境：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

macOS 或 Linux 使用：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

## 配置

复制示例配置，然后按需编辑 `config.toml`：

```powershell
Copy-Item config.example.toml config.toml
```

macOS 或 Linux：

```bash
cp config.example.toml config.toml
```

主要配置包括搜索来源顺序、每次显示数量、首选与回退音质、下载目录、请求间隔和超时。环境变量 `HUIBQ_REQUEST_KEY` 会覆盖 `config.toml` 中的 `request_key`：

```powershell
$env:HUIBQ_REQUEST_KEY = "你的请求密钥"
```

macOS 或 Linux：

```bash
export HUIBQ_REQUEST_KEY="你的请求密钥"
```

## 运行

```powershell
python -m downmusic
```

输入歌名后，程序只搜索当前来源。结果页可输入歌曲编号下载，输入 `n` 才会搜索下一个已配置来源，输入 `s` 返回歌名输入，输入 `q` 退出。下载完成或失败后会返回歌名输入。

## 使用限制

本工具仅用于个人、少量且已获授权的内容下载。请遵守音乐版权、所在地法律以及搜索来源和解析服务的使用条款。禁止使用本工具批量抓取、批量下载、绕过限流或规避来源封禁；来源接口可能随时变更或不可用。
