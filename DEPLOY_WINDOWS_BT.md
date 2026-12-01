# Windows Server 2022 + 宝塔部署教程

适用项目：当前 PUBG 账号工作台；核对日期：2026-10-26。

你的截图是 Windows Server 2022 Datacenter、x64、8GB 内存。可以先按本文部署单机实例；实际容量取决于账号量、访问量、带宽及 PUBG API 配额，不能仅凭内存保证并发数。无需重装系统。

## 0. 按你的需求：公网 IP + 8808 直接访问

如果希望不同网络、不同电脑通过 `http://服务器公网IP:8808` 访问，使用本节的**公网直连方案**。下面第 1 至 14 节原有的本机监听、不开放 8808、域名 HTTPS 配置针对反向代理方案，不适用于本节；两种访问方案按需选一种。

### 0.1 确认服务器有公网入口

从云服务器控制台复制“公网 IPv4”或已绑定的弹性公网 IP。截图的设备名称 `10_0_0_4` 不能当作公网 IP；如果实际地址是 `10.0.0.4`，它属于私网，其他网络不能直接访问。`127.0.0.1` 和 `0.0.0.0` 也不是提供给其他电脑的访问地址。

如果服务器没有公网 IP，需要先由云平台分配公网入口；如果服务器位于路由器或 NAT 后面，需要在网关配置公网 TCP 8808 到服务器 TCP 8808 的端口映射。仅添加 Windows 防火墙规则不能解决没有公网入口的问题。

### 0.2 完成基础安装

沿用第 4、5、6 节上传项目、创建 Windows 虚拟环境、安装依赖和初始化。此访问路径不需要域名、Nginx 或 80/443 端口，宝塔可以继续用于文件和进程管理。

### 0.3 监听所有 IPv4 网卡

当前 `run.py` 已经使用 `host="0.0.0.0"`、`port=8808`、`workers=1`，不需要修改业务代码。先停止旧的本机监听进程或服务，再在服务器 PowerShell 试运行：

```powershell
Set-Location 'C:\Apps\PubgQuery'
$env:PYTHONUTF8 = '1'
& '.\.venv\Scripts\python.exe' -m uvicorn app.main:app --app-dir C:\Apps\PubgQuery --host 0.0.0.0 --port 8808 --workers 1 --no-proxy-headers --no-use-colors
```

这里显式关闭代理头信任，因为用户直接连接应用。`0.0.0.0` 是监听设置，浏览器仍使用真实公网 IP。[Uvicorn 官方监听参数](https://uvicorn.dev/settings/)

### 0.4 放行 Windows 防火墙

另开**管理员 PowerShell**，执行以下命令创建入站规则；如果已有同名规则，先检查现有设置，避免重复创建：

```powershell
New-NetFirewallRule -Name 'PubgQuery-TCP-8808' -DisplayName 'PUBG Query TCP 8808' -Enabled True -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8808 -Profile Any
```

不要关闭整机防火墙。以上仅开放 TCP 8808，不会改变远程桌面和宝塔面板端口规则。[Microsoft 防火墙命令说明](https://learn.microsoft.com/en-us/powershell/module/netsecurity/new-netfirewallrule?view=windowsserver2022-ps)

### 0.5 放行云安全组

在服务器所属云平台控制台找到“安全组/防火墙 → 入站规则”，添加：

| 字段 | 内容 |
| --- | --- |
| 动作 | 允许 |
| 协议 | TCP |
| 目标端口 | 8808 |
| 来源 IPv4 | `0.0.0.0/0`，允许任意外部 IPv4 地址连接 |

若宝塔另有安全模块拦截该端口，也要检查其规则。无需开放 UDP，也不要误把云端口规则加在出站规则中。任意网络可连接表示端口公开，应用原有的批量管理验证和台账登录仍然保留。

### 0.6 验证和开机自启

在服务器检查：

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8808 |
    Select-Object LocalAddress,LocalPort,OwningProcess
Invoke-RestMethod 'http://127.0.0.1:8808/health'
```

应看到 `0.0.0.0:8808` 监听，健康接口正常。再用手机蜂窝网络或其他电脑浏览器打开 `http://服务器公网IP:8808/`；不要只在服务器本机测试公网地址，部分网络不支持公网回环。

如需从另一台 Windows 电脑检查端口，可将下面占位符换成真实公网 IP 后执行：

```powershell
Test-NetConnection -ComputerName '替换为真实公网IP' -Port 8808
```

如果服务器健康接口正常、外部端口测试失败，逐层检查公网 IP/NAT、云安全组和 Windows 防火墙；若监听仍显示 `127.0.0.1`，说明实际运行的还是旧命令。

确认后停止试运行，按第 8 节选择唯一后台托管方式。面板命令或 WinSW XML 的 `<arguments>` 均使用下面这行替换原参数，其他解释器、工作目录、账户权限、自启和日志配置沿用：

```text
-m uvicorn app.main:app --app-dir C:\Apps\PubgQuery --host 0.0.0.0 --port 8808 --workers 1 --no-proxy-headers --no-use-colors
```

停止后再启动对应托管器，并重新检查监听。始终只运行一个应用实例，不要同时保留手动窗口、宝塔托管和 Windows 服务。

此方案使用 HTTP，登录密码和台账资料在传输途中没有 TLS 加密。正式使用时可为 8808 配置 HTTPS，公网地址需要有效证书与相应 TLS 配置。

## 1. 采用什么部署方式（域名 HTTPS 反向代理方案）

推荐链路：

```text
用户浏览器
    ↓ HTTPS，443
宝塔管理的 Nginx 站点
    ↓ HTTP，仅服务器本机
127.0.0.1:8808
    ↓
Uvicorn / FastAPI，1 个 worker
    ↓
本地 config、SQLite 数据库、共享 PUBG API 限流
```

宝塔负责文件、网站、域名、证书、反向代理和网站日志。Python 后台进程优先使用面板中实际可用的自定义命令管理功能；没有该功能时，使用第 8 节 Windows 服务方案。两种后台托管方式只选一种。

宝塔官网确认 Windows 面板支持 Windows Server 2012 及以上系统，并提供 Nginx、Python 等管理能力；当前推荐 Go 重构的极速版。不要把官网“旧版 Python 面板”的 Python 理解为应用所需的解释器，那是面板自身的旧实现，且已停止维护。[宝塔 Windows 官方下载页](https://www.bt.cn/new/product_windows.html)

本项目需要：**Nginx + CPython + requirements.txt 内的依赖**。数据库使用 Python 自带接口访问 SQLite，不用安装 MySQL、Redis、PHP、Node.js 或 Docker。

只有一个应用实例、一个 Uvicorn worker，不使用 `--reload`。后台检测锁和每 Key 限流保存在进程中，多开会造成重复任务与不一致的配额计数；迁移时，使用同一批 Key 的旧实例也必须停止。

## 2. 先准备目录、域名和端口

本文统一使用以下示例路径，命令都在**服务器上的 PowerShell** 执行。若没有 C 盘空间，也可换成 D 盘，但必须同步修改全文路径。

| 项目 | 示例 |
| --- | --- |
| 项目目录 | `C:\Apps\PubgQuery` |
| Python 安装目录 | `C:\Python313` |
| 网站空目录 | `C:\Sites\PubgGateway` |
| Windows 服务目录 | `C:\Services\PubgQuery` |
| 私密备份目录 | `C:\PrivateBackups\PubgQuery` |
| 域名 | `pubg.example.com`，必须换成你自己的域名 |
| 后端地址 | `http://127.0.0.1:8808` |

`pubg.example.com` 是示例，不能用它申请证书或给外网用户访问。截图中的设备名称不能证明服务器公网 IP；从云服务器控制台查询公网 IP。

有域名时，在域名服务商添加 A 记录，将你选择的主机名解析到服务器公网 IPv4。如果配置了 AAAA，也必须确保 IPv6 实际可访问，否则先不要配置 AAAA。

在**云安全组和 Windows 防火墙两处**检查入站规则：

| 端口 | 用途 | 允许来源 |
| --- | --- | --- |
| TCP 80 | HTTP 和常见证书 HTTP 验证 | 网站访问者 |
| TCP 443 | HTTPS 网站 | 网站访问者 |
| 面板实际端口 | 宝塔管理 | 优先只允许你的管理公网 IP |
| 远程桌面实际端口 | Windows 远程管理，常见 3389 | 优先只允许你的管理公网 IP |
| TCP 8808 | 应用内部监听 | 不向公网开放 |

面板端口和安全入口以安装完成的实际提示为准，不要假设一定是 8888。不要关闭整机防火墙；放行必要规则即可。服务器还需能出站访问 DNS、PyPI 和 `https://api.pubg.com`。

无域名时可先在服务器本机试运行。正式通过公网管理账号资料时，使用有有效证书的 HTTPS 域名。

## 3. 安装宝塔 Windows 面板与 Nginx

1. 远程桌面登录这台服务器。
2. 在服务器浏览器打开 [宝塔 Windows 官方下载页](https://www.bt.cn/new/product_windows.html)，下载当前维护的 Windows 极速版。
3. 以管理员身份运行安装程序，安装到英文目录；安装完成后私密保存面板地址、端口、安全入口、账号和密码。
4. 按实际提示登录面板。如果服务器本机能打开、你的电脑打不开，先检查云安全组和 Windows 防火墙中的面板端口及来源限制。
5. 在软件商店安装 **Nginx**，确认运行正常。此项目不需要勾选整套数据库/PHP 环境。
6. 确认 80、443 没有被已有 IIS 或其他程序占用。已有业务时先确定端口安排，不要直接停止别人的站点。

可在 PowerShell 检查监听进程：

```powershell
Get-NetTCPConnection -State Listen -LocalPort 80,443 -ErrorAction SilentlyContinue |
    Select-Object LocalAddress,LocalPort,OwningProcess
```

Nginx 的 Windows 版本适合先承载当前小规模单机部署，但官方提示其性能及扩展能力有限；不要据此承诺高并发容量。[Nginx Windows 官方说明](https://nginx.org/en/docs/windows.html)

## 4. 上传项目并保留原数据

### 4.1 迁移已有项目

先停止旧环境的应用进程，并备份整个原项目，再私密传输到服务器 `C:\Apps\PubgQuery`。原实例停止后再复制数据库，避免遗漏正在写入的 WAL 数据。不要通过公开下载链接传输完整私密项目。

保留这些内容：

| 路径 | 用途 |
| --- | --- |
| `app\`、`static\`、`tools\` | 后端、前端、初始化与备份工具 |
| `requirements.txt`、`run.py`、`CHANGELOG.json` | 依赖、原启动入口、主页更新记录 |
| 整个 `config\` | 管理配置、Key、分组、名单及原台账密钥 |
| 整个 `data\` | 检测结果、台账及数据库必要的旁文件 |

特别保留 `config\groups.json`、`config\accounts.txt`、`config\BN_Accounts.txt`、`config\701_Accounts.txt` 和新增分组的名单文件。7XI 沿用 `accounts.txt`，不要改名为 `7xiAccounts.txt`。不要恢复已移除的悬赏或 Steam 账号管家历史文件。

**`data\ledger.sqlite3` 和原来的 `config\ledger.key` 必须配套迁移。不能用新生成的密钥替代原密钥。**

不要上传 `.venv`、`venv`、`__pycache__`。当前这份项目的 `.venv` 含 `bin/lib`，是 Linux 目录结构，不能在 Windows 直接使用。即使源电脑也是 Windows，虚拟环境仍应在目标服务器重建。

检查不要多套一层目录，必须能直接找到：

```text
C:\Apps\PubgQuery\requirements.txt
C:\Apps\PubgQuery\app\main.py
C:\Apps\PubgQuery\static\index.html
C:\Apps\PubgQuery\tools\init_project.py
```

### 4.2 全新部署

上传代码即可，私密配置由第 6 节交互生成。若有旧数据需要迁移，必须先恢复原 `config` 和 `data`，再运行初始化。

**不要把项目根目录设为 Nginx 静态网站根目录**，否则可能使配置、数据库或密钥可下载。后面使用单独的空目录建站，并把所有应用页面及 API 转发给 FastAPI。

## 5. 安装 Python 与项目依赖

建议选择 **CPython 3.13 的当前维护补丁版、Windows installer (64-bit)**。从 [Python 官方 Windows 下载页](https://www.python.org/downloads/windows/) 下载；不要选择 ARM64、32-bit、源码包或 embeddable package。此版本选择是部署建议，仍需在目标服务器完成以下依赖和启动验收。

安装器中选择自定义安装，保留 pip、venv，使用“为所有用户安装”，将目录设为 `C:\Python313`，可勾选加入 PATH。全用户安装避免后台服务依赖某个桌面用户的个人目录。安装完成重新打开 PowerShell。

```powershell
& 'C:\Python313\python.exe' -c "import sys,platform,sqlite3; print(sys.version); print(platform.python_implementation()); print(platform.architecture()[0]); print(sqlite3.sqlite_version)"
```

应能看到 CPython、64bit 和 SQLite 版本。然后逐条执行，前一条报错时先解决，不要继续跳过：

```powershell
Set-Location 'C:\Apps\PubgQuery'
& 'C:\Python313\python.exe' -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install --upgrade pip
& '.\.venv\Scripts\python.exe' -m pip --isolated install -r requirements.txt --index-url https://pypi.org/simple --only-binary=:all: --timeout 120 --retries 5
& '.\.venv\Scripts\python.exe' -m pip check
& '.\.venv\Scripts\python.exe' -c "import fastapi,uvicorn,aiohttp,yaml,pydantic,cachetools,psutil,cryptography,sqlite3; print('dependencies OK')"
```

这些命令不需要激活环境，不必放宽 PowerShell 的执行策略。以后安装包和启动服务都指定同一个 `.venv\Scripts\python.exe`，避免安装到别的解释器。

若 `.venv` 已经是上传的旧环境，把它改名保留后重新创建，不要在旧环境上覆盖修补。若下载超时，检查服务器到 PyPI 的网络；若提示没有匹配的二进制包，检查 Python 版本、CPython 实现及 x64 架构，不要直接改用源码编译解决。

## 6. 初始化配置和台账

在服务器 PowerShell 中执行：

```powershell
Set-Location 'C:\Apps\PubgQuery'
& '.\.venv\Scripts\python.exe' tools\init_project.py
```

这是当前项目已有的初始化工具，不启动 PUBG 检测：

1. 缺少 `config\config.yaml` 时，让你两次输入批量检测管理密码。
2. 缺少 `config\api_keys.txt` 时，让你输入自己的 PUBG API Key，输入不回显。
3. 补齐缺失的初始名单、分组、数据和日志目录。
4. 首次初始化台账时，输入台账超级管理员用户名和密码；密码不回显。
5. 已有配置和台账会保留，不重置已有用户密码。

若已有 `api_keys.txt` 但文件为空，工具会停止：用私密文件编辑器填入自己的有效 Key 后重试，一行一个 Key；不要把 Key 发到聊天、截图或运行日志。旧 `config.yaml` 中已有的管理密码也不会自动更新，首次上线前自行确认其强度。

**批量检测管理密码与台账用户登录是两个独立认证系统**。台账超级管理员可读所有用户，但只能修改本人记录；批量检测管理验证不能替代台账登录。

配置中的字符串密码必须保留引号，尤其是以 0 开头的密码。不要用 `config.example.yaml` 覆盖旧配置，不要把真实密码写到命令行、教程、服务 XML 或前端文件。

如暂时只想测试页面，可在原 `config\config.yaml` 合并以下配置，避免启动时立即自动查询：

```yaml
scheduler:
  enable_auto_task: false
  interval_hours: 2
  task_gap_seconds: 0
ledger:
  enable_auto_sync: false
  sync_interval_hours: 2
```

不要在 YAML 中重复创建两个同名块，也不要删除其他配置。台账开关只关闭周期同步，保存带游戏 ID 的记录、确认导入或点击同步仍可能请求官方接口。页面验收使用不填游戏 ID 的虚构记录即可。准备就绪后可将两个开关改回 `true`，台账周期保持 2 小时或更长，重启一次生效。

服务运行账户必须能读取代码/Python，并对 `config`、`data`、`logs` 有修改权限；SQLite 需要在数据库目录创建 WAL/SHM 文件，不能只给单个数据库文件写权限。私密目录不应向普通桌面用户或 Everyone 开放读取。

## 7. 先在服务器本机试运行

执行以下完整命令。本文生产部署不使用 `python run.py`，因为其当前入口监听 `0.0.0.0`，这里明确限制为本机反向代理访问。

```powershell
Set-Location 'C:\Apps\PubgQuery'
$env:PYTHONUTF8 = '1'
& 'C:\Apps\PubgQuery\.venv\Scripts\python.exe' -m uvicorn app.main:app --app-dir C:\Apps\PubgQuery --host 127.0.0.1 --port 8808 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-use-colors
```

看到应用启动完成后，另开一个 PowerShell 窗口执行：

```powershell
Invoke-RestMethod 'http://127.0.0.1:8808/health'
(Invoke-RestMethod 'http://127.0.0.1:8808/api/ledger/session').data
```

预期 `/health` 返回 `code: 200`、服务正常，台账会话返回 `ready: True`、`user` 为空。服务器浏览器打开 `http://127.0.0.1:8808/`，应看到批量封禁检测和账号台账两个入口。

这一步成功后，在运行 Uvicorn 的窗口按 **Ctrl+C**，等关闭完成，再设置后台托管。不要同时留下手动运行和后台服务。你自己电脑上的 `127.0.0.1` 指的是你自己电脑，不能用来访问服务器。

Uvicorn 只信任本机反代的转发头；相关参数见 [Uvicorn 官方设置](https://uvicorn.dev/settings/)。

## 8. 设置后台常驻、开机启动

### 方案 A：面板实际提供自定义命令托管时

Windows 面板与 Linux 面板的菜单、插件并不完全一致。只有当前 Windows 面板确实支持**指定解释器、自定义命令、单实例、开机启动和异常重启**时，才用此方案，不必照着 Linux 教程寻找不存在的按钮。

填写原则：

| 字段 | 内容 |
| --- | --- |
| 工作目录 | `C:\Apps\PubgQuery` |
| 可执行文件/解释器 | `C:\Apps\PubgQuery\.venv\Scripts\python.exe` |
| 参数 | 下方参数行 |
| 项目端口 | `8808` |
| 实例/worker | `1` |
| 开机启动、异常重启 | 开启 |
| 环境变量 | `PYTHONUTF8=1` |

参数行：

```text
-m uvicorn app.main:app --app-dir C:\Apps\PubgQuery --host 127.0.0.1 --port 8808 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-use-colors
```

若只有“完整启动命令”输入框，把上面的绝对解释器路径放在参数前面。不要把 PowerShell 的 `&` 符号填进非 PowerShell 的启动器。运行账户应具备前述目录权限，解释器和依赖必须与第 5 节一致；不要选择 Gunicorn、WSGI 或多进程模板。

启动后检查本机健康接口，并在合适的维护时间重启服务器，确认无需登录桌面也能自动恢复。若没有可靠的托管功能，使用下面方案 B。

### 方案 B：Windows 服务托管，宝塔继续管理网站

此方案使用开源 WinSW。它负责 Python 进程常驻，宝塔仍负责 Nginx、域名、HTTPS、文件和站点日志；Python 启停由 Windows“服务”管理。

1. 打开 [WinSW 官方发布页](https://github.com/winsw/winsw/releases/tag/v2.12.0)，下载该稳定版的 `WinSW-x64.exe`，不要使用预发布 alpha 版本。
2. 建立服务和日志目录，将下载文件放进去，重命名为 `PubgQueryService.exe`。

管理员 PowerShell：

```powershell
New-Item -ItemType Directory -Force -Path 'C:\Services\PubgQuery\logs'
```

3. 同目录新建 **`PubgQueryService.xml`**，注意不是 `.xml.txt`，填写：

```xml
<service>
  <id>PubgQuery</id>
  <name>PUBG Query</name>
  <description>PUBG account workspace, single Uvicorn worker</description>
  <executable>C:\Apps\PubgQuery\.venv\Scripts\python.exe</executable>
  <arguments>-m uvicorn app.main:app --app-dir C:\Apps\PubgQuery --host 127.0.0.1 --port 8808 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-use-colors</arguments>
  <workingdirectory>C:\Apps\PubgQuery</workingdirectory>
  <env name="PYTHONUTF8" value="1" />
  <env name="PYTHONUNBUFFERED" value="1" />
  <startmode>Automatic</startmode>
  <delayedAutoStart>true</delayedAutoStart>
  <stoptimeout>120 sec</stoptimeout>
  <onfailure action="restart" delay="30 sec" />
  <serviceaccount>
    <domain>NT AUTHORITY</domain>
    <user>LocalService</user>
  </serviceaccount>
  <logpath>C:\Services\PubgQuery\logs</logpath>
  <log mode="roll-by-size">
    <sizeThreshold>10240</sizeThreshold>
    <keepFiles>8</keepFiles>
  </log>
</service>
```

这里用内置低权限 LocalService 账户运行，无需在 XML 保存 Windows 登录密码。若服务器有特殊网络策略，可改成专用服务账户，并重新配置权限；不要改用桌面窗口维持运行。[WinSW 配置说明](https://github.com/winsw/winsw/blob/v2.12.0/doc/xmlConfigFile.md)、[日志轮换说明](https://github.com/winsw/winsw/blob/v2.12.0/doc/loggingAndErrorReporting.md)

4. 给 LocalService 授权。下列 SID 对应 LocalService，避免中英文 Windows 账户名称差异；在管理员 PowerShell 逐条执行：

```powershell
icacls 'C:\Python313' /grant '*S-1-5-19:(OI)(CI)RX'
icacls 'C:\Apps\PubgQuery' /grant '*S-1-5-19:(OI)(CI)RX'
icacls 'C:\Apps\PubgQuery\config' /grant '*S-1-5-19:(OI)(CI)M'
icacls 'C:\Apps\PubgQuery\data' /grant '*S-1-5-19:(OI)(CI)M'
icacls 'C:\Apps\PubgQuery\logs' /grant '*S-1-5-19:(OI)(CI)M'
icacls 'C:\Services\PubgQuery' /grant '*S-1-5-19:(OI)(CI)RX'
icacls 'C:\Services\PubgQuery\logs' /grant '*S-1-5-19:(OI)(CI)M'
```

这些命令仅增加所需权限，不会移除已有宽泛授权。再通过 `config`、`data` 文件夹“属性 → 安全 → 高级”审查权限：保留 Administrators、SYSTEM 和实际运行账户，移除普通 Users/Everyone 的敏感内容读取权限；若权限来自父目录，先禁用继承并选择转换已有权限，再调整。不要移除管理员自身权限。给后续备份目录做同样限制。

5. 确认第 7 节手动进程已经结束，再安装并启动：

```powershell
Set-Location 'C:\Services\PubgQuery'
.\PubgQueryService.exe install
.\PubgQueryService.exe start
.\PubgQueryService.exe status
Invoke-RestMethod 'http://127.0.0.1:8808/health'
```

正常后，Win+R 输入 `services.msc`，可看到 `PUBG Query`。检查启动类型是自动（延迟启动），可以在这里停止、启动、重启；远程桌面注销后仍运行。安装和命令用法见 [WinSW 官方使用说明](https://github.com/winsw/winsw/blob/v2.12.0/README.md)。

常用管理命令（管理员 PowerShell）：

```powershell
& 'C:\Services\PubgQuery\PubgQueryService.exe' status
& 'C:\Services\PubgQuery\PubgQueryService.exe' stop
& 'C:\Services\PubgQuery\PubgQueryService.exe' start
& 'C:\Services\PubgQuery\PubgQueryService.exe' restart
```

上面四条分别是状态、停止、启动、重启，日常按需要执行其中一条。修改 XML 后先停止再启动；更改服务账户、启动模式或故障恢复设置时，停止后重新安装服务注册项，再启动并检查，不要只改文件就认为系统注册已更新。迁移后不要改动项目/Python路径而忘记同步服务配置。

不要同时用宝塔、WinSW、计划任务各启动一份应用。故障时先看 `C:\Services\PubgQuery\logs` 的错误日志和 Windows 事件查看器，再看项目 `logs\app_current.log`。

## 9. 宝塔创建网站并配置反向代理

1. 建立空目录 `C:\Sites\PubgGateway`。
2. 宝塔“网站 → 添加站点”，绑定自己的域名，站点根目录选择该空目录；选择纯静态、不创建数据库、不启用 PHP。
3. 打开站点设置的“反向代理”，添加代理，目标地址填 `http://127.0.0.1:8808`，代理目录 `/`，发送域名选 `$http_host`（若界面只支持域名就填真实域名），**关闭缓存**，不用内容替换。
4. 若配置 UI 字段不同，以生成的 Nginx 配置为准。检查与下面的关键配置一致。

宝塔反向代理概念和基础流程见 [宝塔官方文档](https://docs.bt.cn/user-guide/site/php/site-config/reverse-proxy)。该文档不能保证与你的 Windows 面板每个按钮完全相同；本文给出配置内容用于核对。

在该站点已有的 `server { ... }` 内配置请求体大小，并将实际生效的 `location /` 替换为下面内容。若宝塔把代理规则存到 include 文件，在对应代理规则编辑；不要再叠加第二个 `location /`：

```nginx
client_max_body_size 10m;

location / {
    proxy_pass http://127.0.0.1:8808;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 120s;
    proxy_send_timeout 120s;
    proxy_cache off;
}
```

这里的 Host 和协议转发是登录与来源校验所必需的。所有页面、API、CSS/JS 都由应用提供，不需要单独上传静态站点。移除该站点可能抢先匹配 `.js`、`.css`、图片等扩展名的静态缓存 location，避免请求被空目录截走；关闭站点/CDN对认证 API 的缓存。保留证书验证所需的 `.well-known` 规则。

保存并使用宝塔的配置检查/重载功能，确认没有 Nginx 语法错误。先在服务器本机确认 `/health`，再通过域名检查。只代理 `/api` 会导致首页及前端文件不可用，本项目按整个 `/` 代理。

## 10. 配置 HTTPS

1. 确认域名 A 记录指向正确公网 IP，80/443 两处防火墙均允许访问。
2. 宝塔站点“SSL/证书”中，按当前面板支持的方式申请 Let's Encrypt 等可信证书，或导入现有证书及私钥。
3. HTTP 验证时让 `/.well-known/acme-challenge/` 的验证文件可访问；不要被全站代理截走。若验证失败，可使用面板支持的 DNS 验证，并按提示添加 TXT 记录。
4. 证书部署成功后访问 `https://你的域名/`，确认浏览器无证书警告，再开启强制 HTTPS。
5. 配置并检查证书自动续期；HTTP 验证续期仍需要相应验证通路，不要随意删除验证规则。

通过浏览器开发者工具确认 HTTPS 登录后会话 Cookie 带有 `Secure`、`HttpOnly`。如果登录或保存提示来源错误，检查公网地址、Host、`X-Forwarded-Proto` 是否一致，以及 HTTPS 的 server 块是否也使用了同一代理配置，不要通过关闭应用的来源校验来解决。

本文假设 Nginx 直接接收用户 HTTPS。若另加 CDN/隧道/负载均衡，需要重新设计可信转发头与缓存规则，不能直接信任公网客户端任意提交的协议头。

## 11. 上线验收

按顺序检查：

1. 域名 HTTPS 首页有两个入口，CSS/JS 加载正常，桌面和手机均可操作。
2. `/health` 正常，`/api/ledger/session` 的 `data.ready` 为 true；健康接口正常不能单独证明台账初始化成功。
3. 批量检测保留 7XI、波妞、701 和原有自定义分组及名单；使用批量检测管理密码验证管理操作。
4. 台账使用自己的用户名、密码登录；普通用户只能操作本人记录，超管查看其他用户时只读。
5. 如需验证台账编辑或导入，使用虚构账号标识及空游戏 ID，检查预览确认流程及前导零保留。
6. 经域名访问 `/config/api_keys.txt`、`/config/ledger.key`、`/data/ledger.sqlite3` 均应返回 404，不能下载；不要打印或截图真实文件内容。
7. 关闭试运行终端、注销远程桌面后仍能访问；安排维护时间重启 Windows，确认面板、Nginx、应用自动恢复。
8. 正式启用定时检测时，确认同 Key 旧实例已停止，仅保留一个 worker。自动任务间隔与共享限流保持项目设置。

程序验收不必触发真实 PUBG 查询。如果你要做代码级后端回归，在独立验证环境安装 `httpx` 后执行 `python -m unittest discover -s tests -v`，仅使用临时文件和 fake HTTP；不要拿生产 Key 对外压测。

## 12. 日常管理与更新

| 操作 | 在哪里做 | 是否重启应用 |
| --- | --- | --- |
| 新增/编辑/导入分组账号 | 网站账号管理，TXT先选分组、预览、确认 | 不需要 |
| 台账新增/修改/导入导出 | 台账本人登录后的页面 | 不需要 |
| 手工修改名单文件 | 宝塔私密文件管理，随后网页“刷新名单” | 不需要 |
| 修改 Python 代码、依赖、Key 或 config.yaml | 文件管理/PowerShell，随后后台托管器重启 | 需要 |
| 修改域名、代理、证书 | 宝塔站点设置，校验并重载 Nginx | 通常不需要重启应用 |
| 看应用日志 | 网站管理日志 / `logs\app_current.log` | 不需要 |
| 看启动失败日志 | 面板进程日志，或 WinSW logs 与事件查看器 | 不需要 |

代码更新流程：

1. 停止唯一应用实例，确认停止完成。
2. 在网站目录之外备份当前完整项目和原 `config`、`data`。
3. 覆盖需要更新的代码、前端资源和 `CHANGELOG.json`；**保留原 config、data 和 ledger.key**，不要拿发布包空目录覆盖它们。
4. 只有依赖有变时，用相同虚拟环境重新安装 requirements，执行 `pip check`。
5. 启动应用，检查本机健康、台账 ready、域名登录和原记录；浏览器必要时强制刷新。
6. 回退时恢复与数据库版本匹配的整套代码和配对数据，不要随意用旧程序打开已经升级的数据库。

不要用 `taskkill /IM python.exe /F` 杀掉整台服务器所有 Python。端口冲突先确认所属进程，再停止对应托管项目。

## 13. 备份与恢复

### 13.1 台账在线备份

项目已有在线一致性备份工具，执行时不启动 PUBG 检测：

```powershell
New-Item -ItemType Directory -Force -Path 'C:\PrivateBackups\PubgQuery'
& 'C:\Apps\PubgQuery\.venv\Scripts\python.exe' 'C:\Apps\PubgQuery\tools\backup_ledger.py' --destination 'C:\PrivateBackups\PubgQuery'
```

每次生成独立的时间戳子目录，其中有数据库快照、**原 ledger.key** 和恢复说明。备份目录按 UTC 标注时间戳。不要在服务运行时只复制 SQLite 主文件作为完整备份，可能遗漏 WAL 中已提交的数据。

### 13.2 每日自动备份

若宝塔 Windows 的计划任务支持执行本机程序/命令，设置每天执行一次上述 Python 备份命令，并检查退出码和生成文件。没有该功能时，使用 Windows“任务计划程序 → 创建任务”：

| 字段 | 填写 |
| --- | --- |
| 名称 | `PUBG Ledger Daily Backup` |
| 安全选项 | 使用有项目读取与备份目录写入权限的账户；无论用户是否登录都运行 |
| 触发器 | 每天一次，自选维护时间，例如服务器当地时间 03:00 |
| 程序或脚本 | `C:\Apps\PubgQuery\.venv\Scripts\python.exe` |
| 添加参数 | `"C:\Apps\PubgQuery\tools\backup_ledger.py" --destination "C:\PrivateBackups\PubgQuery"` |
| 起始于 | `C:\Apps\PubgQuery` |
| 已在运行时 | 不启动新实例 |

先手动运行该备份任务一次，检查“上次运行结果”为 0，并确认生成的文件。这个定时任务只运行备份工具，**不要用它重复启动 Uvicorn**。核对服务器时区，时间显示不一定与自己的电脑相同。

台账在线备份不包括全部配置和批量结果。另行定期在停服维护窗口备份整个 `config`、`data` 以及对应版本代码；保存到另一块磁盘或受控异地存储，设置保留周期并做恢复演练。压缩包本身不等于加密，备份也含敏感数据。

### 13.3 恢复顺序

1. 停止应用，备份当前整套 config、data，确保所有数据库连接关闭。
2. 将当前 `ledger.sqlite3` 及存在的 `ledger.sqlite3-wal`、`ledger.sqlite3-shm` 一起移入私密回退目录保存；不得在服务运行时处理旁文件。
3. 将同一个备份目录的 `ledger.sqlite3` 放回 `data`，其 `ledger.key` 放回 `config`，不要混入另一套数据库的旧 WAL/SHM。
4. 检查服务账户仍可写 config/data/logs，启动后用原台账账号登录，核对记录和解密显示。
5. 恢复全部项目时，批量结果库与其旁文件也须保持同一套停服快照，分组清单和所有名单一起恢复。

如果用过 `LEDGER_DB_PATH`、`LEDGER_KEY_PATH` 自定义路径，初始化、服务运行、备份和恢复必须使用原来同一组绝对路径。不要只在桌面 PowerShell 设置环境变量，却忘记后台服务拥有独立环境。

## 14. 常见故障

| 现象 | 排查和处理 |
| --- | --- |
| 面板无法打开 | 先在服务器本机访问实际面板地址；再核对面板服务、实际端口、安全入口、云安全组和 Windows 防火墙 |
| 提示找不到 python.exe | 核对真实安装路径；使用绝对路径；当前 Linux `.venv` 不能在 Windows 使用 |
| No module named uvicorn/fastapi/cryptography | 用服务命令里同一个 `.venv\Scripts\python.exe -m pip` 安装，不要给面板自身 Python 安装 |
| 本机 health 也访问不了 | 查看唯一应用是否运行；检查启动错误、配置/Key文件是否齐全、8808端口是否被占用 |
| 域名返回 502 | 先检查本机 health；检查 Nginx 目标是否为 `127.0.0.1:8808`；看 Nginx错误日志，不要通过开放公网8808修复 |
| 首页可开但样式丢失 | 确认 static 文件完整；检查 Nginx 静态扩展名 location 是否拦截应用资源；强制刷新 |
| 403 不允许跨站管理操作 | 核对 Host、X-Forwarded-Proto、公网 HTTPS 地址，及 Uvicorn 是否信任本机代理 |
| 台账尚未初始化 | 执行 init_project.py，确认数据库与原密钥存在，重启应用；检查 session 接口 ready |
| SQLite readonly / unable to open | 账户必须能写整个 data 目录及旁文件，能读取原密钥；迁移后检查 ACL 与服务实际运行账户 |
| 密钥不匹配/无法解密 | 立即停服，找回与数据库配对的原 ledger.key；不要生成新密钥覆盖 |
| 超管密码和批量管理密码不通用 | 两个认证系统独立，台账用独立用户登录；初始化不会重置已有密码 |
| 上传 413 | Nginx请求大小设为10m；应用仍有自己的上传限制，不能靠改Nginx无限放大 |
| 8808 已被占用 | `Get-NetTCPConnection -State Listen -LocalPort 8808` 查PID，再 `Get-Process -Id <PID>`；停止对应旧实例 |
| PUBG 401/403/429 | 检查 Key有效性和权限、其他实例占用；429等待共享冷却，不提高worker或绕过限流 |
| HTTPS证书申请/续期失败 | 检查DNS、AAAA、80入站和验证文件代理冲突；按面板提供的DNS验证方式处理 |
| 重启Windows后502 | 检查Nginx和唯一应用是否自启；延迟启动稍后再测；查看服务日志，不要再手动启动第二份 |

本文依据当前源码与官方资料整理；编写教程不代表已登录目标服务器安装、重启或完成真实 API 联网验收。执行时应以目标服务器的实际结果为准。
