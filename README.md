# Telegram Channel Manager

本地部署的 Telegram 频道管理与内容同步平台。它只使用当前已授权账号能够访问的频道；频道和消息的业务事实保存在 MySQL 8.0+ 数据库，网页关闭后后台任务继续运行。前端为中文 Vue 3 管理界面，后端为 FastAPI、Telethon 1.x 和单进程持久任务执行器。

## 项目介绍

### 主要能力

- **频道管理**：读取授权账号实际可访问的频道和超级群，添加后手动启动同步，不会自动监听。
- **历史同步与校准**：按 Telegram 消息 ID 从新到旧分批扫描，游标与业务数据同事务提交；重启后从已提交游标继续。消息按频道和 Telegram 消息 ID 唯一去重，内容相同不产生编辑事件。
- **实时监听**：单个后端进程内只运行一个 Telethon 客户端；仅处理已管理且启用监听的频道，恢复后自动排队校准。遵守 FloodWait，不使用规避限流的方式。
- **媒体下载与导出**：可自动或按需下载图片、视频、文件，默认上限 100 MiB；支持导出单频道或全部已管理频道的 JSON、JSONL、JSON+媒体 ZIP，以及单频道媒体 ZIP。
- **人工审核与对外 API**：在“API 接口”中把频道消息审核为独立发布快照并归入分组，通过独立客户端密钥、短期 Bearer 令牌、Origin 白名单和频率限制向外部网站提供只读接口。
- **可观测与安全**：管理员登录使用 Argon2 哈希、HttpOnly Cookie 和 CSRF 校验；后台任务状态、进度和错误持久化在数据库中；日志写入控制台与 `DATA_ROOT/logs/backend.log`，不记录验证码、密码、API Hash、session 文件或消息正文。

### 技术栈与架构约束

| 层级 | 技术 |
| --- | --- |
| 后端 | Python 3.11 / 3.12、FastAPI、SQLAlchemy 2（async）、Alembic、aiomysql、Telethon 1.x、python-socks |
| 数据库 | MySQL 8.0+（`utf8mb4`，UTC 会话时区） |
| 前端 | Vue 3（Composition API）、TypeScript、Vite、Element Plus、Pinia、Vue Router |
| 实时通信 | WebSocket `/api/v1/ws`（管理员 Cookie + Origin 校验） |

架构约束：

- 后端 API 统一位于 `/api/v1`，频道与消息 ID 在接口和导出中均为字符串。
- 数据库变更统一走 Alembic 迁移，启动时自动执行 `upgrade head`。
- **单进程单实例**：每个后端进程只有一个 Telethon 客户端和一组全局监听器。不要启动多个 Uvicorn worker，也不要部署多个后端实例共享同一套 session 和任务执行器。
- Telegram 相关调用不放在请求处理函数里长时间阻塞，统一由后台任务执行器运行。

### 目录结构

```text
telegram-channel-manager/
├── backend/                 # FastAPI 后端
│   ├── app/                 # 应用代码（api、core、db、schemas、services、telegram、workers、websocket）
│   ├── migrations/          # Alembic 迁移脚本
│   ├── scripts/             # 辅助脚本（生成管理员密码哈希）
│   ├── tests/               # pytest 测试
│   ├── .env.example         # 后端环境变量模板
│   ├── pyproject.toml       # 依赖与项目元数据（uv.lock 锁定版本）
│   └── requirements.txt     # pip 安装入口
├── frontend/                # Vue 3 前端
│   ├── src/                 # 页面、组件、状态与 API 封装
│   ├── .env.example         # 前端环境变量模板
│   └── package.json
├── docker/                  # 容器内 Nginx 配置与启动脚本
│   ├── entrypoint.sh
│   └── nginx.conf
├── docs/                    # 使用教程、设计规范等文档
├── Dockerfile               # 多阶段构建：前端静态资源 + 后端/运行镜像
├── docker-compose.yml       # 容器化启动当前项目（连接已有 MySQL）
├── .env.docker.example      # Docker Compose 环境变量模板
└── README.md
```

## 本地启动

### 环境要求

- Python 3.11 或 3.12（项目在 Python 3.12.4 下开发）
- Node.js 20.19+ 或 22.12+（项目在 Node.js 24 下开发）
- MySQL 8.0+，并预先创建一个 `utf8mb4` 空数据库
- Telegram `TG_API_ID`、`TG_API_HASH` 和一个能访问目标频道的账号（可稍后填写；没有时仍可浏览、导出数据库已有内容）
- 推荐使用 `uv` 管理后端依赖；没有 `uv` 时可用 `venv + pip`

### 1. 准备 MySQL 数据库

在 MySQL 8.0+ 中创建 `utf8mb4` 空数据库，并给应用账号授予该库的建表、改表、索引和读写权限。例如：

```sql
CREATE DATABASE manager CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'manager'@'localhost' IDENTIFIED BY '你的数据库密码';
GRANT ALL PRIVILEGES ON manager.* TO 'manager'@'localhost';
FLUSH PRIVILEGES;
```

### 2. 配置后端 `.env`

```powershell
cd backend
Copy-Item .env.example .env
```

`.env` 已被 Git 忽略，不要提交。按下表填写关键项：

```dotenv
ADMIN_PASSWORD_HASH=         # 必填，管理员密码哈希（见下一步）
SESSION_SECRET=              # 必填，至少 16 字符的随机会话密钥（见下一步）
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=manager
MYSQL_PASSWORD=你的数据库密码
MYSQL_DATABASE=manager
DATA_ROOT=./data             # 可选，默认 backend/data
HOST=127.0.0.1
PORT=8000
COOKIE_SECURE=false          # 本地 HTTP 访问保持 false
CORS_ORIGINS=http://127.0.0.1:5173
```

可选配置：

- `TG_API_ID`、`TG_API_HASH`：Telegram 应用凭证，填入后才能在网页中登录 Telegram。
- `TG_PROXY_URL`：直连 Telegram 超时或需要代理时填写，格式为带端口的 `http://`、`socks4://` 或 `socks5://` 地址（例如 `http://127.0.0.1:10809`），留空为直连。也可在网页「系统设置 → Telegram 代理」中配置：系统设置优先，留空时回退到该环境变量。顶栏右上角显示代理（或直连）到 Google 的连通性状态，点击状态标签可立即重新检测。
- `MEDIA_MAX_BYTES`：单个媒体文件大小上限，默认 `104857600`（100 MiB）。

> 缺少 `ADMIN_PASSWORD_HASH` 或 `SESSION_SECRET` 不足 16 字符时，后端会直接拒绝启动；MySQL 配置不完整或连接失败时同样启动失败。

### 3. 安装后端依赖

推荐方式（`uv`）：

```powershell
cd backend
uv sync --frozen --extra test --python 3.12
```

没有 `uv` 时改用虚拟环境：

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 4. 生成管理员密码哈希与会话密钥

```powershell
cd backend
& .\.venv\Scripts\python.exe scripts\hash_admin_password.py
& .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

- 第一条命令交互式输入密码（至少 12 个字符，不回显），将输出的哈希值填入 `.env` 的 `ADMIN_PASSWORD_HASH`。**不要把密码明文写入 `.env`。**
- 第二条命令输出的随机字符串填入 `.env` 的 `SESSION_SECRET`。

### 5. 启动后端

```powershell
cd backend
& .\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

首次启动会自动执行 Alembic `upgrade head` 建表/升级，随后启动后台任务执行器。健康检查：

```powershell
curl http://127.0.0.1:8000/api/v1/health
```

如需手动执行迁移（例如排查问题时），在 `backend` 目录运行：

```powershell
& .\.venv\Scripts\python.exe -m alembic upgrade head
```

### 6. 启动前端

新开一个终端：

```powershell
cd frontend
npm ci
npm run dev
```

前端默认运行在 `http://127.0.0.1:5173`，开发服务器会把 `/api/v1` 代理到 `http://127.0.0.1:8000`（含 WebSocket）。前端环境变量模板为 `.env.example`，默认 `VITE_API_BASE=/api/v1`，本地开发一般无需修改。

### 7. 访问与初始化

1. 浏览器打开 `http://127.0.0.1:5173`，使用管理员密码登录。
2. 进入“系统设置”，填写并登录 Telegram 账号、接收验证码（如有两步验证再输入密码）。
3. 在“发现频道”选择有权限的频道并添加，然后按需启动历史同步、开启监听或下载媒体。

### 常用检查命令

```powershell
cd backend
& .\.venv\Scripts\python.exe -m compileall -q app
& .\.venv\Scripts\python.exe -m pytest -q
cd ..\frontend
npm run typecheck
npm run build
npm run lint
npm test
```

运行后端测试需要可用的 MySQL 8.0+ 测试库：默认复用 `backend/.env` 的 MySQL 连接信息，在同一实例上使用（必要时自动创建）`tcm_test` 数据库；也可设置 `TCM_TEST_MYSQL_URL` 指向 `tcm_test` 或以 `tcm_test_` 开头的专用库。测试会清空该测试库中的表，不会触碰 `MYSQL_DATABASE` 指向的业务库。

## Docker 启动

除本地启动外，也可以用 Docker 运行本项目：镜像采用多阶段构建，运行阶段在同一个容器内由 Nginx 提供前端静态文件，并把 `/api/v1`（含 WebSocket `/api/v1/ws`）反向代理到容器内的单进程 Uvicorn（`127.0.0.1:8000`）；后端启动时自动执行 Alembic `upgrade head`。**MySQL 不在容器内启动**，直接连接服务器上已有的 MySQL 8.0+。

相关文件：`Dockerfile`、`docker-compose.yml`、`docker/nginx.conf`、`docker/entrypoint.sh`、`.dockerignore`、`.env.docker.example`。

> 后端必须单进程单实例运行，不要为同一套数据启动多个容器副本，也不要覆盖启动命令添加 `--workers`。

### 1. 准备服务器上的 MySQL

确认 MySQL 8.0+ 已启动，并已创建 `utf8mb4` 空数据库与账号（同“本地启动 → 1. 准备 MySQL 数据库”）。如果 MySQL 与容器在同一台服务器上，账号需要允许来自容器网络的连接，例如：

```sql
CREATE DATABASE manager CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'manager'@'%' IDENTIFIED BY '你的数据库密码';
GRANT ALL PRIVILEGES ON manager.* TO 'manager'@'%';
FLUSH PRIVILEGES;
```

若账号只允许 `'manager'@'localhost'`，请补充容器网段授权，或参考下文“连接宿主机 MySQL 的注意事项”改用 `network_mode: host`。

### 2. 引用服务器上已有的 Python 镜像（可选）

`Dockerfile` 的基础镜像可通过构建参数覆盖，默认是 `node:22-alpine`（构建前端）和 `python:3.12-slim`（运行后端）。如果服务器上已有 Python（或 Node）镜像，不必重新拉取，直接在项目根目录 `.env` 中填写镜像名/标签：

```dotenv
NODE_IMAGE=node:22-alpine
PYTHON_IMAGE=python:3.12-slim
```

`docker-compose.yml` 会自动把它们作为 `build.args` 传给构建；单独执行 `docker build` 时使用 `--build-arg`：

```bash
docker build \
  --build-arg NODE_IMAGE=node:22-alpine \
  --build-arg PYTHON_IMAGE=<服务器上的 python 镜像:标签> \
  -t telegram-channel-manager .
```

说明：

- Docker 构建时会优先使用本地已存在的同名镜像，不会主动拉取；服务器上的镜像如果不是 `python:3.12-slim`（例如 `python:3.12` 或内网仓库镜像），改成实际镜像名即可。
- 如果服务器上已经有可用的 Python 运行环境、不需要容器化，直接按“本地启动”运行即可，与 Docker 方式相互独立。

### 3. 生成管理员密码哈希与会话密钥

```bash
docker build -t telegram-channel-manager .
docker run --rm -it telegram-channel-manager python scripts/hash_admin_password.py
docker run --rm telegram-channel-manager python -c "import secrets; print(secrets.token_urlsafe(48))"
```

第一条交互式命令输入管理员密码（至少 12 个字符，不回显），输出 `ADMIN_PASSWORD_HASH`；第三条输出 `SESSION_SECRET`。也可以用服务器上的 Python 环境直接执行 `backend/scripts/hash_admin_password.py` 与同样的 `secrets` 命令。

### 4. 配置环境变量

```bash
cp .env.docker.example .env
```

Windows PowerShell 用 `Copy-Item .env.docker.example .env`。编辑项目根目录的 `.env`：

- 填入 `ADMIN_PASSWORD_HASH`、`SESSION_SECRET`，以及服务器 MySQL 的 `MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_DATABASE`。
- **含 `$` 符号的值必须用单引号包裹**（如 `ADMIN_PASSWORD_HASH='$argon2id$v=19$...'`），否则 Docker Compose 会把它当作变量插值，导致哈希或口令损坏。
- 容器访问宿主机 MySQL 默认填 `MYSQL_HOST=host.docker.internal`（Compose 已配置 `host.docker.internal:host-gateway`）；MySQL 在其它服务器时填实际地址。
- 可选变量 `TG_API_ID`、`TG_API_HASH`、`TG_PROXY_URL`、`MEDIA_MAX_BYTES` 不用时保持注释，不要写成空值；使用宿主机代理时可填 `TG_PROXY_URL=http://host.docker.internal:10809`。

### 5. 启动项目

Compose 方式（推荐）：

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f app
curl http://127.0.0.1:8080/api/v1/health
```

不使用 Compose 时，单条 `docker run` 命令启动：

```bash
docker run -d --name tcm \
  --restart unless-stopped \
  -p 8080:80 \
  -v tcm_data:/app/backend/data \
  -e ADMIN_PASSWORD_HASH='<管理员密码哈希>' \
  -e SESSION_SECRET='<至少 16 字符的随机密钥>' \
  -e MYSQL_HOST=host.docker.internal \
  -e MYSQL_PORT=3306 \
  -e MYSQL_USER=manager \
  -e MYSQL_PASSWORD='<数据库密码>' \
  -e MYSQL_DATABASE=manager \
  -e DATA_ROOT=/app/backend/data \
  -e HOST=127.0.0.1 \
  -e PORT=8000 \
  -e COOKIE_SECURE=false \
  -e CORS_ORIGINS=http://localhost:8080,http://127.0.0.1:8080 \
  --add-host=host.docker.internal:host-gateway \
  telegram-channel-manager
```

说明：

- `docker run` 的 `-e` 由 shell 处理引号，可直接使用单引号包裹含 `$` 的哈希；Linux 需保留 `--add-host=host.docker.internal:host-gateway`（Docker Desktop 可省略），若 `MYSQL_HOST` 填的是服务器 IP 则可不加。
- 可选 Telegram 配置通过 `-e TG_API_ID=... -e TG_API_HASH=... -e TG_PROXY_URL=...` 追加，不使用时不要传空值。
- 修改配置或升级版本时，`docker rm -f tcm` 后重新执行 `docker run`（数据在 `tcm_data` 卷中不会丢失）；被 `docker rm` 删除的命名卷需要重新指定为 `-v tcm_data:/app/backend/data` 才会恢复挂载。

浏览器打开 `http://127.0.0.1:8080`（或 `http://localhost:8080`），使用管理员密码登录；后续初始化步骤与本地启动相同。

**常用维护命令**

```bash
docker compose logs -f app    # 查看日志
docker compose restart app    # 重启容器
docker compose down           # 停止并删除容器（保留 tcm_data 数据卷）
docker compose down -v        # 连同数据卷删除，会清空 session/媒体/导出，慎用
git pull && docker compose up -d --build   # 更新代码并重建，启动时自动迁移数据库
```

`tcm_data` 命名卷挂载到容器 `/app/backend/data`，保存 Telegram session、媒体、导出文件与后端日志；MySQL 数据仍保存在服务器原有 MySQL 中。

### 连接宿主机 MySQL 的注意事项

- **账号权限**：容器默认通过 Docker 网桥访问宿主机，MySQL 看到的来源不是 `127.0.0.1`，需给对应用户授权容器来源（如 `'manager'@'%'` 或 Docker 网桥网段）。若只允许 `'manager'@'localhost'` 且不便改授权，可在 `docker-compose.yml` 的 `app` 服务中使用 `network_mode: host`（同时删除 `ports` 映射；此时容器直接监听宿主机 `80` 端口，并把 `MYSQL_HOST` 改为 `127.0.0.1`）。
- **MySQL 监听地址**：确认 MySQL 没有只绑定 `127.0.0.1`（`bind-address` 需允许 Docker 网桥访问，或采用上面的 `network_mode: host`）。
- **防火墙**：需允许 Docker 网桥访问 MySQL 端口（默认 `3306`）。

### 端口映射与访问方式

- 容器内 Nginx 监听 `80`，后端 Uvicorn 仅监听容器内 `127.0.0.1:8000`，**后端端口不对外发布**。
- 默认映射宿主机 `8080` → 容器 `80`（Compose 可用 `.env` 的 `APP_PORT` 覆盖，例如 `APP_PORT=9090`；`docker run` 直接修改 `-p`）。
- 修改宿主机端口或域名后，必须同步把 `CORS_ORIGINS` 改为浏览器实际访问的来源，否则登录后的写请求与 WebSocket 会因 Origin 校验失败返回 403/被关闭。
- 若在容器前再放置 HTTPS 反向代理，设置 `COOKIE_SECURE=true`、`CORS_ORIGINS=https://tcm.example.com`，并确保代理支持 WebSocket 升级；此时不要以 `COOKIE_SECURE=false` 暴露到公网。

### Docker 环境变量

| 变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `ADMIN_PASSWORD_HASH` | 是 | 无 | 管理员密码的 Argon2 哈希；含 `$`，Compose `.env` 中需用单引号包裹 |
| `SESSION_SECRET` | 是 | 无 | 会话密钥，至少 16 字符 |
| `MYSQL_HOST` | 是 | 无 | 服务器 MySQL 地址；宿主机 MySQL 填 `host.docker.internal` |
| `MYSQL_PORT` | 否 | `3306` | 数据库端口 |
| `MYSQL_USER` | 是 | 无 | 数据库用户 |
| `MYSQL_PASSWORD` | 是 | 无 | 数据库密码 |
| `MYSQL_DATABASE` | 是 | 无 | 数据库名（`utf8mb4`） |
| `DATA_ROOT` | 否 | `/app/backend/data` | 容器内数据目录，保存 session、媒体、导出与日志，须挂载卷持久化 |
| `HOST` | 否 | `127.0.0.1` | 后端监听地址：仅容器内 Nginx 访问，保持默认；改为非本机地址时必须同时设置 `COOKIE_SECURE=true` |
| `PORT` | 否 | `8000` | 后端监听端口，需与 `docker/nginx.conf` 中 `proxy_pass` 一致，不建议修改 |
| `COOKIE_SECURE` | 否 | `false` | 仅 HTTPS 访问时设为 `true` |
| `CORS_ORIGINS` | 否 | `http://localhost:8080,http://127.0.0.1:8080` | 允许的浏览器来源（管理接口写操作与 WebSocket Origin 校验） |
| `TG_API_ID` | 否 | 未设置 | Telegram 应用 ID |
| `TG_API_HASH` | 否 | 未设置 | Telegram 应用 Hash |
| `TG_PROXY_URL` | 否 | 未设置 | Telegram 代理，带端口的 `http://`/`socks4://`/`socks5://` 地址 |
| `MEDIA_MAX_BYTES` | 否 | `104857600` | 单个媒体下载大小上限（字节） |
| `APP_PORT` | 否 | `8080` | 仅 Compose：宿主机映射端口 |
| `NODE_IMAGE` | 否 | `node:22-alpine` | 仅构建：前端构建基础镜像，可填服务器本地镜像 |
| `PYTHON_IMAGE` | 否 | `python:3.12-slim` | 仅构建：后端运行基础镜像，可填服务器本地镜像 |
| `VITE_API_BASE` | 否 | `/api/v1` | 仅构建参数：前端 API 基址，保持相对路径以便同源代理 |

注意：`.env`、Telegram session、媒体与日志均不会打进镜像（已由 `.dockerignore` 排除），请勿把 `.env` 提交到版本控制。容器日志输出到 stdout/stderr（`docker compose logs` 或 `docker logs`），后端同时写入 `DATA_ROOT/logs/backend.log`。

## 线上部署

### 部署架构

推荐的线上拓扑为：**Nginx（HTTPS 终止 + 静态前端 + 反向代理） → Uvicorn（仅监听本机，单进程） → MySQL 8.0+**。

- 前端构建产物为纯静态文件，由 Nginx 直接提供。
- `/api/v1` 反向代理到后端本机端口，其中 `/api/v1/ws` 需要 WebSocket 升级支持。
- 后端只监听 `127.0.0.1`，不直接暴露到公网；管理后台与对外接口均经 Nginx 的 HTTPS 入口访问。
- 后端必须单进程运行，**不要使用 `--workers`**，也不要启动多个后端实例。

### 1. 服务器准备

- 安装 Python 3.11/3.12、Node.js 20.19+/22.12+（仅构建前端时使用）、MySQL 8.0+、Nginx 与证书（如 Let's Encrypt）。
- 创建部署目录（示例为 `/opt/tcm`），将项目代码放到 `/opt/tcm`。
- 在 MySQL 中创建独立业务库与最小权限账号（只授予该库权限）。

### 2. 配置后端生产环境变量

在 `/opt/tcm/backend/.env` 中配置：

```dotenv
ADMIN_PASSWORD_HASH=<按“本地启动”步骤生成的管理员密码哈希>
SESSION_SECRET=<至少 16 字符的随机字符串>
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=manager
MYSQL_PASSWORD=<数据库密码>
MYSQL_DATABASE=manager
DATA_ROOT=/var/lib/tcm/data
HOST=127.0.0.1
PORT=8000
COOKIE_SECURE=true
CORS_ORIGINS=https://tcm.example.com
```

要点：

- `COOKIE_SECURE=true`：线上必须使用 HTTPS。后端在非本机监听且未开启 `COOKIE_SECURE` 时会拒绝启动。
- `CORS_ORIGINS` 填写实际访问管理后台的 HTTPS 来源（多个用英文逗号分隔）；WebSocket 的 Origin 校验也使用同一列表。
- `DATA_ROOT` 建议使用独立于代码目录的绝对路径，便于备份与持久化。该目录保存 Telegram session、媒体、导出文件和日志。
- `TG_API_ID`、`TG_API_HASH`、`TG_PROXY_URL` 仅后端读取；代理地址需能连接 Telegram 的 TCP 端口。
- `.env` 权限收紧为仅运行用户可读（如 `chmod 600`），且不要纳入版本控制。

安装后端依赖（不需要测试依赖时可不加 `--extra test`）：

```bash
cd /opt/tcm/backend
uv sync --frozen --python 3.12
```

创建数据目录并确认运行用户有读写权限：

```bash
sudo mkdir -p /var/lib/tcm/data
sudo chown -R tcm:tcm /var/lib/tcm/data
```

### 3. 构建前端

```bash
cd /opt/tcm/frontend
npm ci
npm run build
```

构建产物位于 `frontend/dist`，由 Nginx 提供。生产环境保持 `VITE_API_BASE=/api/v1`（与 `.env.example` 一致）。

### 4. 用 systemd 守护后端进程（单实例）

创建 `/etc/systemd/system/tcm-backend.service`：

```ini
[Unit]
Description=Telegram Channel Manager Backend
After=network.target mysql.service

[Service]
Type=simple
User=tcm
Group=tcm
WorkingDirectory=/opt/tcm/backend
ExecStart=/opt/tcm/backend/.venv/bin/python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

启动并设置开机自启：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now tcm-backend
sudo systemctl status tcm-backend
curl http://127.0.0.1:8000/api/v1/health
```

说明：

- 不要添加 `--workers`，也不要创建多个 service 实例。
- 后端启动时会自动执行 Alembic `upgrade head`；日志同时输出到控制台（`journalctl -u tcm-backend -f`）和 `DATA_ROOT/logs/backend.log`。
- Windows 服务器可用 NSSM 或任务计划程序按同样的单进程命令注册为服务。

### 5. 配置 Nginx 反向代理与 HTTPS

Nginx 需要同时完成三件事：提供前端静态文件（SPA 路由回退到 `index.html`）、转发 `/api/v1`、为 `/api/v1/ws` 升级 WebSocket。

```nginx
server {
    listen 80;
    server_name tcm.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    http2 on;
    server_name tcm.example.com;

    ssl_certificate     /etc/letsencrypt/live/tcm.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/tcm.example.com/privkey.pem;

    root /opt/tcm/frontend/dist;
    index index.html;

    # 前端使用 history 路由，未命中的路径回退到 index.html
    location / {
        try_files $uri $uri/ /index.html;
    }

    # WebSocket：保留升级头并放宽长连接超时
    location = /api/v1/ws {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 3600s;
    }

    # 其余 API（含管理接口与对外 /api/v1/public/）
    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
    }
}
```

配置完成后执行 `sudo nginx -t && sudo systemctl reload nginx`。

部署注意事项：

- 若只想向外部网站开放只读接口，可在 Nginx 仅对外暴露 `/api/v1/public/`，管理后台另走受保护的入口；外部网页的 Origin 必须与“访问凭证”中配置的白名单完全一致。
- 代理与访问日志不要自定义记录 `Authorization`、`X-API-Key` 或请求正文。
- 对外接口默认关闭，需在后台“系统设置/接口设置”中启用；长期密钥只在创建或轮换时显示一次，须保存在外部网站服务端。
- 如需本机临时访问远程管理后台，可优先使用 SSH 隧道（`ssh -L 8000:127.0.0.1:8000 user@server`）而不是暴露端口。

### 6. 数据持久化与备份

需要持久保存并定期备份的内容有两部分：

1. MySQL 数据库（业务数据、任务和设置）；
2. `DATA_ROOT` 目录（按手机号隔离的 Telegram session、媒体文件、导出文件、日志）。

备份前先停止后端服务，恢复时先恢复数据库与目录并检查权限，再启动后端。不要把 `.env`、Telegram session 或备份文件提交到 Git。更新版本时：拉取代码 → 更新后端依赖 → 重新构建前端 → 重启 `tcm-backend`，启动时的 Alembic 会自动升级数据库结构。

## 接口调用

项目提供两类 HTTP 接口：管理后台使用的 `/api/v1/*` 接口（管理员 Cookie + `X-CSRF-Token`，仅由本系统前端调用）和面向外部网站的**对外只读接口** `/api/v1/public/*`。以下为对外只读接口的调用方式。

### 准备与开启

1. 在后台“API 接口 → 分组”创建分组并设置固定标识（`slug`，例如 `resources`，只能包含小写字母、数字和连字符，`tokens` 为保留标识）。
2. 在“API 接口 → 审核”中将需要公开的频道消息审核发布到该分组；带附件的消息须先下载并预览附件。原消息编辑后该条会标记为“需复审”，不会自动改写已发布内容。
3. 在“API 接口 → 访问凭证”创建客户端，指定可读分组和外部网页的 HTTPS Origin（如 `https://example.com`，只写协议、域名和端口）。创建或轮换时返回的 `api_key`（长期密钥）只显示一次。
4. 在“API 接口 → 接口设置”中启用对外接口（**默认关闭**，未启用时所有对外接口返回 404）。

### 鉴权流程

对外接口采用“长期密钥 → 短期浏览器令牌”两级鉴权，按用途隔离：

| 凭证 | 使用位置 | 传递方式 |
| --- | --- | --- |
| `api_key` 长期密钥 | 仅外部网站**服务端** | 请求头 `X-API-Key` |
| 短期访问令牌 | 外部网站服务端换取后下发到浏览器 | 请求头 `Authorization: Bearer <token>` |

- 长期密钥不得放入网页代码、浏览器存储或 URL；浏览器请求若携带 `X-API-Key` 会被拒绝（`403 server_key_in_browser`）。
- 换取令牌的请求不能带 `Origin` 头（`403 server_only`），必须由服务端发起。
- 浏览器携带短期令牌请求时，请求的 `Origin` 必须与换取令牌时声明的 `origin` 一致，且在该客户端允许的 Origin 列表中，否则返回 `403 origin_forbidden`。
- 默认令牌有效期 10 分钟；密钥轮换、客户端停用，或对应分组停用/移除后，已签发令牌立即失效。

### 接口列表

| 方法与路径 | 鉴权 | 说明 |
| --- | --- | --- |
| `POST /api/v1/public/tokens` | `X-API-Key` | 服务端换取短期访问令牌 |
| `GET /api/v1/public/{slug}` | `Bearer` | 分页查询指定分组中已审核发布的内容 |
| `GET /api/v1/public/{slug}/{item_id}/media` | `Bearer` | 下载该条内容关联的已审核附件 |

#### 1. 服务端换取短期令牌

```bash
curl -X POST "https://tcm.example.com/api/v1/public/tokens" \
  -H "X-API-Key: <长期密钥>" \
  -H "Content-Type: application/json" \
  -d '{"group_slugs":["resources"],"origin":"https://example.com"}'
```

请求体：`group_slugs` 为分组标识数组（须为当前客户端可读且已启用的分组），`origin` 为外部网页来源。

响应示例：

```json
{
  "access_token": "<短期令牌>",
  "token_type": "Bearer",
  "expires_at": "2026-12-25T02:45:00+00:00",
  "expires_in": 600
}
```

#### 2. 查询分组内容

```bash
curl "https://tcm.example.com/api/v1/public/resources?type=image&date_from=2026-01-01T00:00:00Z&date_to=2026-02-01T00:00:00Z&page=1&page_size=30" \
  -H "Authorization: Bearer <短期令牌>"
```

查询参数：

| 参数 | 说明 |
| --- | --- |
| `date_from` / `date_to` | 按内容发布时间筛选，须为带时区的 ISO 8601 时间（如 `2026-01-01T00:00:00Z`）；`date_from` 不能晚于 `date_to` |
| `type` | 内容类型：`text`、`image`、`video`、`document` |
| `page` | 页码，默认 `1`（从 1 开始） |
| `page_size` | 每页条数，默认 `30`，最大 `100` |

结果按内容发布时间倒序，响应示例：

```json
{
  "items": [
    {
      "id": "0d1c8f0e-6a0f-4d1e-9f7a-2b8c9d0e1f2a",
      "title": "示例标题",
      "summary": "示例摘要",
      "text": "示例正文",
      "tags": ["资讯"],
      "links": [],
      "content_time": "2026-01-15T08:00:00+00:00",
      "type": "image",
      "media": {
        "filename": "photo.jpg",
        "mime_type": "image/jpeg",
        "size_bytes": 123456,
        "download_path": "/api/v1/public/resources/0d1c8f0e-6a0f-4d1e-9f7a-2b8c9d0e1f2a/media"
      }
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 30
}
```

说明：无附件的记录 `media` 为 `null`；仅当已审核且本地文件仍存在时才返回 `media` 及 `download_path`。

#### 3. 下载已审核附件

`download_path` 是相对路径，须以管理系统的 API 根地址（如 `https://tcm.example.com`）解析，并携带同一短期令牌：

```bash
curl -H "Authorization: Bearer <短期令牌>" \
  -o photo.jpg \
  "https://tcm.example.com/api/v1/public/resources/<item_id>/media"
```

浏览器中不能直接把 `download_path` 放进 `<img src>` 或普通下载链接（无法携带 `Authorization` 头），应通过 `fetch` 获取 Blob：

```js
const API_BASE = 'https://tcm.example.com'
const mediaUrl = new URL(item.media.download_path, API_BASE)
const response = await fetch(mediaUrl, {
  headers: { Authorization: `Bearer ${token}` }
})
if (!response.ok) throw new Error(`下载失败: ${response.status}`)
const blob = await response.blob()
const objectUrl = URL.createObjectURL(blob)
```

图片（`image/*`，SVG 除外）和视频（`video/*`）以内联方式返回，其余类型作为附件下载；服务端会校验文件校验和，附件发生变化时返回 `409 media_changed`，需在后台重新下载预览并重新审核。

### 错误格式与限制

错误响应统一为：

```json
{ "error": { "code": "origin_forbidden", "message": "网页来源无权访问" } }
```

常见状态码与 `code`：

| 状态码 | `code` | 含义 |
| --- | --- | --- |
| 401 | `credential_required` / `invalid_credential` / `invalid_token` | 缺少凭证、密钥无效或令牌无效/已过期 |
| 403 | `server_key_in_browser` / `server_only` / `origin_forbidden` | 浏览器误用长期密钥、在浏览器侧换取令牌、Origin 不在白名单 |
| 404 | `not_found` / `media_not_found` | 接口未启用、分组不存在或附件不存在 |
| 409 | `media_changed` | 附件内容已变化，需重新审核 |
| 422 | `timezone_required` / `invalid_range` / `invalid_type` | 时间缺少时区、时间范围无效、类型无效 |
| 429 | `rate_limited` | 请求超出频率限制 |

默认限制：令牌有效期 10 分钟、每客户端每分钟最多 60 次请求、调用日志仅记录客户端、分组、状态码、耗时和时间并保留 30 天；均可在“API 接口 → 接口设置”中调整。线上调用须通过 HTTPS 反向代理访问，代理与访问日志不得记录 `X-API-Key`、`Authorization` 或请求正文；完整交互示例也可在后台“API 接口 → 接口文档”查看。
