# Yunpan HLS Proxy

使用百度网盘作为HLS媒体文件存储的Python Web代理服务。

## 架构设计

```
播放器请求
    ↓
FastAPI Web服务
    ↓
请求解析 & 路径转换
    ↓
百度网盘API
    ↓
本地缓存 (可选)
    ↓
返回给播放器
```

## 核心功能

- **透明代理**: 播放器无需感知实际存储方式
- **百度网盘集成**: 通过API直接从网盘获取文件
- **HLS支持**: 完整支持m3u8播放列表和ts分片文件
- **本地缓存**: 减少网盘API调用，提升性能
- **URL重写**: 自动处理m3u8中的相对路径

## 项目结构

```
hls_yunpan/
├── api/
│   └── index.py               # Vercel serverless 入口 (from app.main import app)
├── app/
│   ├── main.py                # create_app() 工厂 + 本地 uvicorn 启动
│   ├── routes/
│   │   ├── admin.py           # 管理路由
│   │   ├── catalog.py         # 目录 API 代理（生产，/api/catalog/*）
│   │   ├── health.py          # 健康检查
│   │   ├── hls.py             # HLS 代理路由
│   │   └── metadata.py        # metadata.txt 读取路由
│   ├── services/
│   │   ├── baiduyun_service.py    # 百度网盘服务（列表/下载/流式/上传）
│   │   ├── cache_service.py       # 文件内容缓存 + fsid 委托
│   │   ├── fsid_store.py          # fsid 存储抽象 (内存/磁盘/Redis)
│   │   ├── hls_proxy_service.py   # HLS代理服务（请求流水线）
│   │   ├── metadata_service.py    # metadata.txt 解析
│   │   └── segment_source.py      # 内容源抽象 (本地/网盘)
│   ├── upload.py                  # 上传 CLI（委托 BaiduYunService）
│   └── utils/
│       └── m3u8_parser.py         # M3U8解析/重写/生成
├── config/
│   └── settings.py            # 配置管理 (唯一配置源)
├── web/
│   ├── index.html             # 影库首页（变体 A）
│   ├── play.html              # 播放页（支持带 inline 详情 + metadata 回退）
│   ├── css/
│   │   ├── library.css        # 影库首页样式
│   │   └── play.css           # 播放页样式
│   └── js/
│       ├── library.js         # 影库首页逻辑
│       └── play.js            # 播放页逻辑
├── prototype/                 # 一次性原型，参考用，不要在生产用
│   ├── README.md
│   ├── home.html
│   ├── home.css
│   ├── home.js
│   └── catalog_proxy.py
├── vercel.json                # Vercel 部署配置
├── package.json               # Vercel CLI 脚本
├── requirements.txt           # 依赖包
├── .env.example              # 环境变量模板
└── start.sh                  # 启动脚本
```

## 快速开始

### 1. 安装依赖

```bash
# 创建虚拟环境
python3 -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 安装依赖
pip install -r requirements.txt
```

### 2. 配置百度网盘

编辑 `.env` 文件，添加百度网盘 access_token：

```bash
ACCESS_TOKEN=xxxx
```
 
### 3. 启动服务

```bash
# 使用启动脚本
chmod +x start.sh
./start.sh

# 或直接运行
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 4. 使用服务

服务启动后，通过以下URL访问：

- **影库首页**: `http://localhost:8000/`（重定向到 `/web/`） 或 `http://localhost:8000/web/`
- **播放页**: `http://localhost:8000/web/play.html?path=<fan_code>`
- **健康检查**: `http://localhost:8000/health`
- **HLS代理**: `http://localhost:8000/hls/{网盘文件路径}`
- **目录 API 代理**: `http://localhost:8000/api/catalog/*`（前端 → 上游目录 API）

**示例**：
```bash
# 影库首页
http://localhost:8000/

# 播放网盘中的视频
http://localhost:8000/hls/video.m3u8

# 分片文件会自动代理
http://localhost:8000/hls/segment_0001.ts
```
 

## 网盘文件组织

在百度网盘中，HLS文件应按 `YUN_PATH_PREFIX`（默认 `/apps/asitanokibou/movies`）组织：

```
/apps/asitanokibou/movies/
├── video1.m3u8
├── video1/
│   ├── segment_0001.ts
│   ├── segment_0002.ts
│   └── ...
└── video2.m3u8
```

## 配置说明

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `ACCESS_TOKEN` | 百度网盘 access_token（默认 token）。有 `ACCESS_TOKENS` 时被忽略 | - |
| `ACCESS_TOKENS` | 有序 token 池（逗号分隔），第一个是默认 token；顺序即探测优先级 | 空 |
| `ALLOWED_ACCESS_TOKENS` | 调用方可以点名借用的 token（逗号分隔）；为空 = 只接受 `ACCESS_TOKEN`。池里的 token 自动可用，无需重复列出 | 空 |
| `ALLOW_ANY_ACCESS_TOKEN` | 开放模式：接受任意覆盖 token（白名单失效）。⚠️ 仅用于不对公网开放的实例，见下文 | `False` |
| `DEBUG` | 调试模式（同时控制是否开放 `/docs`） | `True` |
| `HOST` | 服务监听地址 | `0.0.0.0` |
| `PORT` | 服务监听端口 | `8000` |
| `CACHE_DIR` | 缓存目录 | `./cache` |
| `CACHE_TTL` | 缓存过期时间(秒) | `3600` |
| `CACHE_ENABLED` | 是否启用磁盘缓存（只读文件系统如 Vercel 设为 `false`） | `True` |
| `CACHE_SEGMENTS` | 是否缓存 HLS 分片文件 | `False` |
| `YUN_PATH_PREFIX` | 网盘 HLS 存储根路径（`/hls/{path}` 映射到 `<YUN_PATH_PREFIX>/{path}`） | `/apps/asitanokibou/movies` |
| `LOCAL_PATH` | 本地 HLS 文件目录（存在则自动启用本地模式） | `./local_hls` |
| `REDIS_URL` / `REDIS_TOKEN` | Redis / Upstash (Vercel KV) 地址，用于跨实例存储 fsid | - |
 
> `REDIS_URL` / `REDIS_TOKEN` 同时兼容 Vercel/Upstash 注入的变量名：
> `KV_REST_API_URL`/`KV_REST_API_TOKEN` 与 `UPSTASH_REDIS_REST_URL`/`UPSTASH_REDIS_REST_TOKEN`。
> 一旦配置了 Redis，fsid 将存入 Redis（不受 `CACHE_ENABLED` 影响）。

> **本地模式**：当 `LOCAL_PATH` 目录存在时自动启用，所有文件只从本地读取，缺失返回 404，不会回落到网盘（完全离线）。想回落到网盘就删除/改掉 `LOCAL_PATH`。

## 用另一个网盘账号播放（覆盖 token）

播放链接可以带 `?access_token=`，指定时**只用它**去取内容，不指定时才用配置里的 `ACCESS_TOKEN`：

```bash
# 用默认 token
curl http://localhost:8000/hls/ABC-123/playlist.m3u8

# 用该链接自带的 token
curl 'http://localhost:8000/hls/ABC-123/playlist.m3u8?access_token=<另一个账号的token>'
```

要点：

1. **默认关闭**：token 必须在 `ALLOWED_ACCESS_TOKENS` 白名单里，否则 `401`，且不会发起任何网盘请求。不设白名单时本服务只是「任意网盘账号的开放代理」，所以不接受野生 token。
2. **会写进 playlist**：`/hls` 返回的 m3u8 里每条 URI（分片、变体、`#EXT-X-MAP`、`#EXT-X-MEDIA`）都会追加同一个 token —— 否则相对地址会丢掉 query，第二个分片就取不到。该响应头因此改为 `private, no-store`。
3. **缓存按 token 隔离**：内容缓存与 fsid 缓存都以 token 指纹为作用域，两个账号不会互相看到对方的结果；默认 token 的作用域为空，缓存布局与改造前完全相同。
4. **`/metadata` 同步支持**：与 `/hls` 用同一个 token，保证元数据和分片来自同一个账号。`/api/catalog/*` 不支持，它的上游地址与 token 是服务端配置。
5. **本地模式忽略该参数**：内容来自磁盘，凭证不参与，也不做白名单校验。

### 开放模式：接受任意 token

不想维护白名单时，可以设 `ALLOW_ANY_ACCESS_TOKEN=true` —— 白名单失效，任何非空 token 都被接受（仍按各自的 token 作用域隔离缓存）。

> ⚠️ **风险**：开启后本服务等于**任意百度网盘账号的代理**。任何能访问到这个地址的人，都可以拿自己的 token 经**你的 IP 和带宽**拉他自己的文件；你的网盘 API 配额也会被别人消耗，且日志里只能看到「有人用了某个 token」，无法追溯是谁。
>
> 因此**仅建议**在以下情况开启：服务只监听 localhost 或内网、不暴露到公网；或者公网上有独立的鉴权/防火墙把它挡住，且调用方都是可信的。反过来，只要服务地址是公开的，就应当继续用 `ALLOWED_ACCESS_TOKENS`。
>
> 开启时启动日志会打一条 `WARNING` 提醒。

> 浏览器播放页：`movie_web/play.html?path=<fan_code>&access_token=<覆盖 token>` 已支持带覆盖 token 播放（前端只把该参数追加到播放入口 URL 上，分片 URL 由本服务注入）。token 不会出现在页面展示与控制台里。库页（`index.html`）不会把 token 传下去，Android 深链 `hlspan://play/<code>` 也不带 token。

## 多账号：片子在哪个盘不确定

配置一条有序的 token 池，播放列表请求会按顺序逐个尝试，第一个取到内容的账号胜出：

```bash
ACCESS_TOKENS=token_主力账号,token_第二个账号,token_第三个账号
```

- **第一个就是默认 token**：没有 token 的请求（包括不注入 token 的分片）用它；它的缓存作用域为空，缓存布局与单账号时完全一样。
- **顺序即优先级**：同一个文件在多个盘上时，**配置靠前的赢**（不做内容比对）。改顺序 = 改「播哪个版本」，也顺带改了平均延迟 —— 把最常用的账号放第一位。
- **只有播放列表与 metadata 探测**：分片靠 m3u8 里注入的 token 定位，不会再探测。
- **显式 token 会关掉探测**：链接上带 `?access_token=` 就只在那个账号里找，找不到直接 `404`，不替你换账号。
- **胜出账号决定分片凭证**：胜出的是默认账号 → m3u8 不带 token；胜出的是其它账号 → m3u8 每条 URI 都注入它的 token。

失败怎么处理（`errno` 已可区分，所以按类分治）：

| 上游结果 | 处理 | 该账号多久内不再被尝试 |
|---|---|---|
| 凭证失效（errno ‑6） | 跳过，继续下一个 | 10 分钟 |
| 这个账号没这个文件（errno ‑9/‑12） | 跳过；该目录 60 秒内不再重列 | 无 |
| 超时 / 5xx / 其它 errno | 跳过并记住「出过错」 | 60 秒 |

所有账号都没找到时：期间没有任何上游错误 → `404`；有过上游错误 → `502`（不能把上游故障报成「文件不存在」）。

> **成本**：每多一个账号，首次探测某目录就多一轮目录列举（整目录分页拉取）。目录「试过」的记账把稳态成本压回本地查找，但**探测请求会打到所有账号的网盘 API** —— 所以服务不要直接暴露公网；对外时请保持白名单模式并考虑在前面加鉴权/限流。

> **新鲜度**：目录「试过」的窗口是 60 秒，因此往盘里**新加**的文件最多 60 秒后才可见（单账号时也一样，这是负向缓存的代价）。

## 上传文件到网盘

```bash
# 上传单个文件（默认目标根为 YUN_PATH_PREFIX）
python -m app.upload video.ts --retries 5

# 上传目录（5 并发 + 断点续传）
python -m app.upload ./my_videos /apps/asitanokibou/movies/my_videos -w 5

# 跳过超过 100MB 的文件、不续传、覆盖同名
python -m app.upload ./my_videos /apps/asitanokibou/movies/my_videos --max-size 100MB --no-resume -o overwrite
```

上传逻辑（含重试）由 `BaiduYunService` 提供，CLI 只负责参数解析与进度展示。默认上传成功后删除本地文件，加 `--no-delete-after-upload` 保留。

## Vercel 部署

项目从**仓库根目录**部署到 Vercel，本地和 Vercel 运行的是同一个应用实例。

- 入口：`api/index.py`（`from app.main import app`，由 `@vercel/python` 直接托管 ASGI 应用）
- 配置：`vercel.json`（所有路径路由到 `/api/index`）
- 脚本：根目录 `package.json`（`vercel dev` / `vercel --prod`）

### 部署步骤

```bash
# 安装 Vercel CLI
npm i -g vercel

# 部署
vercel --prod
```

### 必需的环境变量（在 Vercel 后台配置）

```
ACCESS_TOKEN=<百度 token>
CACHE_ENABLED=false        # Vercel 文件系统只读（仅 /tmp 可写）
DEBUG=false
```

### fsid 存储（推荐）

Vercel 是无状态的，fsid 内存缓存在冷启动后会丢失。建议在
**Vercel Marketplace → Storage** 添加 **Upstash Redis** 集成，它会自动注入
`KV_REST_API_URL` / `KV_REST_API_TOKEN`，代码会自动识别并把 fsid 存入 Redis，
从而跨实例、跨冷启动共享，进一步减少百度网盘 API 调用。

fsid 存储后端按优先级自动选择：**Redis > 磁盘(`CACHE_ENABLED`) > 内存**。

## API端点

### GET /health
健康检查接口

**响应**:
```json
{
  "status": "ok",
  "service": "yunpan-hls-proxy",
  "message": "服务运行正常"
}
```

### GET /hls/{path:path}
HLS代理接口

**参数**:
- `path`: 网盘文件路径

**示例**:
```
GET /hls/video.m3u8
GET /hls/video/segment_0001.ts
```

## 性能优化

1. **本地缓存**: 减少网盘API调用
2. **异步处理**: 使用asyncio提升并发性能
3. **分块传输**: 支持大文件流式传输
4. **CORS支持**: 允许跨域请求

## 注意事项

1. **网盘限流**: 百度网盘可能有API调用频率限制
2. **access_token有效期**: access_token可能过期，需要定期更新
3. **带宽限制**: 免费账号可能有下载速度限制
4. **缓存空间**: 注意监控本地缓存大小
5. termux :
   ```shell
    pkg update
    pkg upgrade
    #因为需要rust来编译某些包
    pkg install clang rust make pkg-config
    pip install -U pip setuptools wheel 
    #指定当前的android版本
    export ANDROID_API_LEVEL=$(getprop ro.build.version.sdk)
  ```

## 待优化功能

- [ ] 支持更多网盘服务 (阿里云盘、天翼云盘)
- [ ] 缓存清理策略优化
- [ ] 监控和日志分析
- [ ] Docker支持
- [ ] 认证和权限控制

## License

MIT