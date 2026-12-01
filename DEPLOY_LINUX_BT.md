# Linux 宝塔部署教程 · v2.6.0

服务器版主页 `/` 提供批量封禁检测 `/batch.html` 和账号台账 `/ledger.html`。旧的名单、动态分组和检测结果继续使用。台账使用独立登录。

## 1. 数据库怎么选

本项目直接使用 **SQLite**，无需在宝塔新建 MySQL 数据库，也不需要 Redis 或 Node.js。Python 自带 SQLite 接口；台账使用事务、WAL 和在线备份。适合当前单机、单进程部署。[Python 官方说明](https://docs.python.org/3.13/library/sqlite3.html)、[SQLite 在线备份说明](https://www.sqlite.org/backup.html)。

| 文件 | 用途 | 是否必须备份 |
| --- | --- | --- |
| `data/ledger.sqlite3` | 用户、密码哈希、加密账号资料、封禁历史、会话 | 是，用提供的在线备份脚本 |
| `config/ledger.key` | 解密台账资料的原始密钥 | 是，必须与数据库配对 |
| `data/results.sqlite3` | 原有批量检测结果与排行基准 | 是 |
| `config/config.yaml` | 原有批量检测配置 | 是 |
| `config/groups.json`、`config/*Accounts.txt`、`config/accounts.txt` | 动态分组和账号名单 | 是 |
| `config/api_keys.txt` | PUBG API Key | 是，私密保管 |

账号资料载荷加密保存，台账用户登录密码以加盐哈希保存。游戏 ID、分类、状态等检索字段保存在数据库中。磁盘与备份目录需要限制访问，恢复数据库时使用与之配对的原密钥。

## 2. 升级前先备份

在宝塔停止原 Python 项目，再把原项目完整备份到网站目录之外。上传本版代码时保留服务器原有的 `config/`、`data/`，不要用空目录替换它们。不要上传本机的 `.venv*`，Linux 需要重新建环境。

下面统一假设项目目录为 `/www/wwwroot/pubg-query`，服务运行用户为宝塔常见的 `www`；如果你的面板显示其他路径或用户，整篇命令应同步替换。

**不要把项目根目录直接配置为可下载的静态网站目录。** 项目根目录含数据库和密钥；后面通过反向代理访问 Uvicorn，由应用仅公开 `static/` 的页面资源。

## 3. 安装 Python 并创建环境

宝塔“软件商店”安装 Nginx 和 Python 项目所需环境；在“网站 → Python项目”使用面板支持的 Python 环境。不同宝塔版本入口名称可能稍有不同，以当前面板为准。[宝塔官方文档](https://docs.bt.cn/)、[官方 Python 项目管理字段说明](https://docs.bt.cn/ai-ops/mcp/tools-reference/)。

推荐 **CPython 3.11 或更高版本、64位**。先在宝塔终端验证实际路径，下面的 `/usr/bin/python3.11` 是示例，务必替换为你机器上的真实 CPython 路径：

```bash
/usr/bin/python3.11 -c "import sys,platform,sqlite3; print(sys.version); print(platform.python_implementation()); print(sqlite3.sqlite_version)"
```

输出实现必须是 `CPython`，并且可以导入 `sqlite3`。然后：

```bash
cd /www/wwwroot/pubg-query
/usr/bin/python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip --isolated install -r requirements.txt --index-url https://pypi.org/simple --only-binary=:all: --timeout 120 --retries 5
.venv/bin/python -c "import fastapi,uvicorn,aiohttp,yaml,cryptography,sqlite3; print('dependencies OK')"
```

安装失败时先确认正在使用 `.venv/bin/python`；不要让面板安装依赖到另一个 Python。若 `--only-binary` 提示找不到 `cryptography` 等包，检查 CPU 架构、系统版本和 CPython 实现；不要直接套用以前 Windows/PyPy 的虚拟环境。

## 4. 检查批量检测配置

保留原来的 `config/config.yaml`、Key 和名单文件。原有 `admin_password` 如含前导零必须写成带引号的字符串。`config/groups.json` 存储已创建的分组，不要覆盖。

初次安装需要从你已有可用项目复制这些私密配置；发布压缩包不附带账号名单、API Key 或管理员凭据。若暂时不想自动检测，可在原配置中设置：

```yaml
scheduler:
  enable_auto_task: false
  interval_hours: 2
```

注意与现有 YAML 合并，不能删除其他配置。

## 5. 初始化账号台账与超级管理员

准备可写目录，并确保面板实际运行用户能写入 `config/` 和 `data/`。如运行用户不是 `www`，替换下列命令中的用户和组。

```bash
cd /www/wwwroot/pubg-query
mkdir -p data logs
chown -R www:www /www/wwwroot/pubg-query
chmod 700 config data
```

用相同运行用户执行交互初始化，不要把密码放在命令行或公开配置示例中：

```bash
sudo -u www /www/wwwroot/pubg-query/.venv/bin/python /www/wwwroot/pubg-query/tools/setup_ledger.py
```

按提示输入你指定的超级管理员账号和初始密码；密码输入不回显，前导零会完整保留。脚本只创建数据库和密钥，不会执行 PUBG 检测，也不会导入你的 Excel 账号。

如果系统没有 `sudo`，可用 root 在终端执行同一脚本，随后修正权限：

```bash
/www/wwwroot/pubg-query/.venv/bin/python /www/wwwroot/pubg-query/tools/setup_ledger.py
chown -R www:www config data logs
chmod 600 config/ledger.key data/ledger.sqlite3
```

已有台账再次运行脚本不会重置密码。正常改密请登录网页右上角“修改密码”，需要原密码，成功后所有旧会话失效。用户名和登录密码不会写入前端。

也可首次通过环境变量 `LEDGER_SUPERADMIN_USERNAME`、`LEDGER_SUPERADMIN_PASSWORD` 初始化；优先级高于可选私密文件 `config/ledger.yaml`。推荐交互脚本，避免长期保留明文初始密码。环境变量或私密配置中的初始密码不会覆盖数据库里已修改的密码。

支持用 `LEDGER_DB_PATH`、`LEDGER_KEY_PATH` 指定绝对路径；一旦使用，启动项目、初始化和备份必须保持同一组环境变量。默认路径始终以项目目录为基准。

## 6. 先在终端试运行

```bash
cd /www/wwwroot/pubg-query
.venv/bin/python -m uvicorn app.main:app --app-dir /www/wwwroot/pubg-query --host 127.0.0.1 --port 8808 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1
```

另开终端：

```bash
curl http://127.0.0.1:8808/health
curl http://127.0.0.1:8808/api/ledger/session
```

第一条应返回服务正常；第二条应有 `ready: true` 和 `user: null`。确认后按 Ctrl+C 结束试运行，避免与面板项目占用同一端口。

## 7. 宝塔添加 Python 项目

进入“网站 → Python项目 → 添加项目”，参考填写：

| 配置项 | 填写内容 |
| --- | --- |
| 项目路径 | `/www/wwwroot/pubg-query` |
| 项目名称 | `pubg-query` |
| Python 环境 | 与上面安装依赖的 CPython 一致 |
| 启动方式 | 命令行启动 |
| 运行用户 | `www`，与文件权限一致 |
| 端口 | `8808` |
| 启动命令 | 下面的完整绝对路径命令 |
| 安装依赖 | 若面板使用另一个解释器，不在面板重复安装；以上面 `.venv` 的安装为准 |

启动命令：

```bash
/www/wwwroot/pubg-query/.venv/bin/python -m uvicorn app.main:app --app-dir /www/wwwroot/pubg-query --host 127.0.0.1 --port 8808 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1
```

必须使用 **1个 worker、一个项目实例**，不加 `--reload`。原有 PUBG 共享限流和后台检测锁在单进程内工作，多开会产生重复任务及独立配额计数。台账的到期处理复用该进程中的轻量任务，不会额外调用 PUBG API。

开启项目开机启动/异常重启（如果面板提供），查看项目运行日志，确认启动成功。不要同时保留终端手动启动或另一个同 Key 实例。

## 8. 域名、反向代理与 HTTPS

域名解析到服务器公网IP。在宝塔给项目绑定域名；如果当前版本未自动生成反向代理，可另建 Nginx 站点，把网站请求代理到 `http://127.0.0.1:8808`。

在站点现有 `server` 块里使用以下 `location /`；替换原来的同名 location，不能再添加第二个冲突项：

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

删除该站点原先匹配 `.js`、`.css`、`.xlsx` 等扩展名的静态直出 location，避免绕开应用或把项目源码目录作为静态目录。静态前端由应用的 `static/` 挂载提供；下载模板经过登录验证。

在宝塔站点申请 SSL 证书并启用 HTTPS，再根据需要强制 HTTPS。**对公网提供账号管理时使用 HTTPS 地址登录**。代理要正确传递 Host 和协议，否则会遇到来源验证403或 Cookie 问题。Uvicorn只信任本机代理传来的转发头。[FastAPI 官方 HTTPS 部署说明](https://fastapi.tiangolo.com/deployment/https/)。

防火墙/云安全组开放80、443；8808保持本机监听，无需开放 SQLite 端口。其他电脑通过你的域名访问，不能使用它们自己的 `127.0.0.1`。若前面另有穿透服务，转发到该 HTTPS 站点或正确配置可信代理，保留公网 Host 与原始协议。

## 9. 网页验收

1. 打开域名，看到“批量封禁检测”和“账号台账”两个大卡片。
2. 第一项检查原有分组、名单、统计、检测和日志是否保留。
3. 第二项用初始化时的超级管理员登录。注册两个普通测试用户并分别添加记录，检查账号、分类、历史和导出数据相互隔离。
4. 超管可在“所属用户”切换全部用户；其他用户记录为只读，本人记录可编辑。
5. 新增账号后“登记封禁”，选择北京时间和天数，核对预计解封时间；列表只显示倒计时。可以重新登记并查看历史。到期后最迟下一次30秒后台检查或读取时恢复正常；页面可见时自动刷新。
6. 下载模板，把编号和手机号以文本录入。导入先预览，确认后保存到当前用户。旧表格可沿用，密码类列会忽略。
7. 导出包含当前支持的账号资料。删除先入回收站，可以恢复。列表默认50条一页。
8. 顶部“官网同步”同步本人台账，保存带游戏 ID 的记录或导入后也会加入队列。服务器版列表分别展示官方状态和历史手动记录，手机端使用账号卡片。备注、比赛资料、编辑和历史收在“查看更多”。
9. 台账不会自动登录账号或修改平台密码。官方API不提供明确的临时封禁解封日期，解封倒计时只来自你的手动登记。

### 台账官网同步与两小时定时任务

默认自动开启：启动后检查一轮，随后每轮结束等待2小时；最近2小时内已处理的记录会跳过。新注册用户、添加游戏ID和Excel导入无需重启，下一轮自动纳入；保存操作也会自动加入本人同步队列。台账同步与原批量检测共用Key配额和任务锁，繁忙时排队。账号较多时一轮可能耗时较长，页面可继续操作，不要通过增加worker加速。

可选配置，合并到原 `config/config.yaml` 后重启一次：

```yaml
ledger:
  enable_auto_sync: true
  sync_interval_hours: 2
```

该开关独立于原有`scheduler.enable_auto_task`；关闭只停止周期轮次，网页主动同步和保存后同步仍然可用。手动重复同步在120秒内复用最近尝试。已删除/回收站记录及没有游戏ID的记录不请求官方接口；同步时改了游戏ID则丢弃旧ID的在途结果。

调用接口使用原有 `PubgApiClient`、共享限流与429冷却，不另建Key或绕过限额。官方默认Key额度为每分钟10次，实际以上游响应头为准；最近比赛详情不消耗该Key配额。[PUBG官方限流说明](https://documentation.pubg.com/en/rate-limits.html)。

接口：`POST /api/ledger/sync`支持空JSON对象（本人全部）或`record_id`（本人单条），返回202；`GET /api/ledger/sync-status`查看本人任务；`POST /api/ledger/sync-cancel`取消本人任务。超级管理员可以查看他人同步结果，但手动同步和修改只作用于本人台账。查询失败保留上次数据，异常不会默认为正常。

## 10. 在线备份与恢复

不要在程序运行时只复制 `ledger.sqlite3` 主文件，可能遗漏 WAL 中已提交的数据。提供的脚本使用 SQLite 在线备份接口：

```bash
sudo -u www /www/wwwroot/pubg-query/.venv/bin/python /www/wwwroot/pubg-query/tools/backup_ledger.py --destination /www/backup/pubg-private
```

先保证 `/www/backup/pubg-private` 对运行用户可写，并且位于网站目录之外。每次创建独立目录，包含一致性数据库快照、原始 `ledger.key` 和恢复说明。可以在宝塔计划任务中每天执行此命令；备份目录也含敏感数据，不要开放下载权限。

恢复步骤：

1. 停止 Python 项目，备份当前整个 `data/` 和 `config/` 以便回退。
2. 将同一份备份里的 `ledger.sqlite3` 放回 `data/`，`ledger.key` 放回 `config/`。
3. 原有 `ledger.sqlite3-wal`、`ledger.sqlite3-shm` 必须在项目停止后移出数据目录保存，不能混用另一套数据库的旧旁文件。不要删除正在运行的数据库旁文件。
4. 恢复运行用户的所有权与 600 权限，启动项目，用原账号登录验证资料可读。
5. 如果使用自定义数据库路径，按原路径恢复。还原整个旧版项目时应保持程序版本与数据库版本匹配。

原批量检测的名单、分组、Key、结果库应另外备份。不要把私密数据库、密钥或原始 Excel 加入代码仓库、发布包或公开下载链接。

## 11. 常见问题

| 现象 | 检查方法 |
| --- | --- |
| No module named fastapi/uvicorn/cryptography | 用启动命令中的绝对 `.venv/bin/python -m pip install -r requirements.txt` 安装，检查面板是否换了 Python |
| 台账尚未初始化 | 在同一项目路径、同一环境变量下执行初始化脚本，再重启一次 |
| 502 | 项目未启动、端口填错、启动命令错误；先用本机 `curl /health` 检查 |
| 403 不允许跨站管理操作 | Nginx Host、X-Forwarded-Proto与访问地址不一致，或多层代理没有正确传递协议 |
| 数据库 readonly / unable to open | 运行用户必须能写整个data目录（WAL需要旁文件）以及config目录和原密钥；不要只给数据库文件写权限 |
| 密钥不匹配 / 无法解密 | 停止服务，恢复与数据库配对的原 `ledger.key`；不要重新生成密钥 |
| 改配置后超管密码没变 | 初始化配置不会覆盖已有哈希；登录网页使用“修改密码” |
| 上传413 | Nginx请求上限应至少8MB；应用本身限制Excel文件5MB，base64请求会稍大 |
| 导入出现错误行 | 查看预览中的工作表和行号；补全标识、时间/天数，输入列转文本，不执行Excel公式 |
| 页面仍是旧样式 | 确认上传了所有static文件，再强制刷新浏览器 |

代码升级后需要重启项目一次；之后网页新增用户、台账编辑、导入、重新登记封禁以及原有分组/名单更新都不需要重启。
