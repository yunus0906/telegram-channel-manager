# syntax=docker/dockerfile:1

# 基础镜像均可通过 --build-arg 或 .env 覆盖，便于直接引用服务器本地已有镜像
ARG NODE_IMAGE=node:22-alpine
ARG PYTHON_IMAGE=python:3.12-slim

# ---------- 前端构建阶段 ----------
FROM ${NODE_IMAGE} AS frontend-builder
WORKDIR /build/frontend

# 先安装依赖，利用层缓存；package-lock.json 保证可复现
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
# 前端默认以同源 /api/v1 访问后端，由容器内 Nginx 反向代理
ARG VITE_API_BASE=/api/v1
ENV VITE_API_BASE=${VITE_API_BASE}
RUN npm run build

# ---------- 运行时镜像 ----------
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/nginx/sites-enabled/default

WORKDIR /app/backend

# 安装后端依赖（仅主依赖，不安装 test 依赖）；保持可编辑安装，使 app 源码从 /app/backend 加载
COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install --no-cache-dir -e .

# 复制后端其余文件：alembic.ini、migrations、scripts 等
COPY backend/ ./

# 前端静态文件与 Nginx 配置（单容器内由 Nginx 提供静态资源并反向代理 /api/v1）
COPY --from=frontend-builder /build/frontend/dist /usr/share/nginx/html
COPY docker/nginx.conf /etc/nginx/conf.d/tcm.conf
COPY docker/entrypoint.sh /usr/local/bin/tcm-entrypoint.sh
RUN chmod +x /usr/local/bin/tcm-entrypoint.sh \
    && mkdir -p /app/backend/data

VOLUME ["/app/backend/data"]
EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=5 \
    CMD python -c "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1/api/v1/health', timeout=3).read()" || exit 1

# 默认启动 Nginx + 单进程 Uvicorn；传入命令时直接执行（例如生成密码哈希）
ENTRYPOINT ["/usr/local/bin/tcm-entrypoint.sh"]
