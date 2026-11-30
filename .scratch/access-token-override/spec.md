# 播放链接支持指定 access_token · Spec

> 分支：`hls_yunpan` @ `feat/access-token-override`（从 `main` 切出，**不推远端、不 merge**；合并时机由站点主人决定）。
> 本文只覆盖 `hls_yunpan`。`movie_api` / `movie_web` 本次**不改**，见 §8。

## 1. 问题

`hls_yunpan` 用**一个** `ACCESS_TOKEN`（构造 `BaiduYunService` 时固定）代理百度网盘上的 HLS 内容。想让**某一条播放链接**用**另一个**网盘账号的 token 去取内容，而不改服务端配置、不影响其它链接。

## 2. 目标与非目标

**目标**

- `/hls/{path}` 等播放相关端点接受 `?access_token=…`；**指定时**用该 token 请求网盘，**不指定时**回落到配置里的 `ACCESS_TOKEN`。
- 不指定 token 时，行为与今天**逐字节一致**（上游调用、m3u8 内容、缓存布局、响应头）。
- 覆盖 token 与默认 token 的内容缓存 / fsid 缓存**互不可见**。
- 覆盖 token 不可能泄漏进服务端日志。

**非目标**

- 不做 token 的签发、存储、轮换、审计、限流。
- 不做多租户配额 / 计费。
- 不改 `movie_api` 的 `playback_url` 生成，也不改 `movie_web` 播放页（见 §8）。

## 3. 术语

见 `hls_yunpan/GLOSSARY.md`：**默认 token** / **覆盖 token** / **token 作用域**。

## 4. 契约

### `GET /hls/{path}`、`GET /metadata/{path}`

| 参数 | 默认 | 说明 |
|---|---|---|
| `access_token` | 无 | 覆盖 token。省略或空串 → 使用默认 token |

- 覆盖 token **不在**白名单内 → `401`，body `{"detail": "access_token 不在允许列表内"}`，**不发起任何上游调用**，**不回显 token 原文**。
- 覆盖 token 在白名单内但已失效/过期（上游 `errno -6`）→ `401`，detail 指明「请求传入的 token 无效或已过期」。
- 默认 token 失效 → 维持现状的 `502/500` 语义，detail 指明「服务端默认 token 无效」（不能把运维故障说成用户的问题）。
- 白名单命中且值**等于**默认 token → 视为未指定（走默认作用域、m3u8 不注入 token）。
- 本地模式（`LOCAL_PATH` 存在）→ `access_token` 被忽略，且不做白名单校验（不涉及网盘）。

### `GET /metadata/{path}` 同步支持

`/metadata` 与 `/hls` 必须是**同一个账号视角**，否则元数据与分片来自两个账号。

`/api/catalog/*` **不支持** —— 它的上游 base 与 token 都是服务端侧配置，不接受客户端覆盖（防开放代理）。

## 5. 已决决策

| # | 决策 | 关键理由 / 被否掉的选项 |
|---|---|---|
| D1 | 载体 = query `?access_token=…` | 唯一同时适用于 hls.js、Safari 原生 HLS、`<video>` 直连的形式；header 与 cookie 都有覆盖不到的播放器，path 段会把密钥塞进日志与目录结构 |
| D2 | **必做**：把 token 注入 m3u8 里每个 URI | 相对 URL 解析会丢掉 base 的 query（实测 `seg.ts` 相对 `playlist.m3u8?access_token=X` 解析结果不含 token），不注入则第二个分片就失效 |
| D3 | 白名单 `ALLOWED_ACCESS_TOKENS`，为空 = 只接受默认 token（功能默认关闭） | 不接受任意 token：否则服务变成**任意网盘账号的开放代理**。放原文而非 sha256：与 `ACCESS_TOKEN` 同一保密级别，指纹换不来等级只多一步运维算术 |
| D4 | 缓存隔离 = 每个 key 加 token 作用域前缀，拼在 `CacheService` / `FsidStore` 这一层 | 不加前缀会串号（A 账号的 fsid 去下 B 账号的文件）；「覆盖模式走无缓存」不可接受——分片拿 fsid 每次都要先 `list` 一遍目录 |
| D5 | 作用域前缀在**默认 token 下为空**（key 与今日完全相同） | 覆盖 token 用 `sha256(token)[:12]`。空前缀 = 现有磁盘 / Redis 缓存不会因本次改造全部失效 |
| D6 | 泄漏面处理：删掉 `download_url` 日志行；给 `httpx`/`httpcore` 挂脱敏 `Filter`；覆盖 token 时 m3u8 响应头 `private, no-store` | token 进 URL 已不可避免，至少不主动写日志、不让中间层缓存带 token 的 playlist；分片响应头维持现状（`no-cache`） |
| D7 | `BaiduYunService.for_token(token)` 返回**共享同一个 `httpx.AsyncClient`** 的轻量视图 | 调用点签名不变、连接池只有一个；`for_token(...).close()` 必须是 no-op，不能关掉共享 client |
| D8 | 不前置校验 token 有效性，白名单即准入闸门 | 省掉一次 30s 超时风险的网络往返；无效 token 在首次 `list`/`filemetas` 就暴露 |
| D9 | 注入范围 = URI 行（分片行 + 变体行）+ `#EXT-X-MAP` / `#EXT-X-MEDIA` / `#EXT-X-I-FRAME-STREAM-INF` 的 URI 属性；**绝对 `http(s)://` URI 原样不动** | 不注入 `#EXT-X-MAP` 会让 fMP4 直接挂；改绝对 URI 等于替别人决定去哪个源取流 |
| D10 | 错误语义：覆盖 token 鉴权失败 `401`，默认 token 失败维持 `500/502` | 排查链路（用户 vs 运维）完全不同 |

## 6. 改动面

| 文件 | 改动 |
|---|---|
| `config/settings.py` | 新增 `allowed_access_tokens`（`str`，逗号分隔，`property` 切分；pydantic 的 list 字段会被当 JSON 解析，故用 `str`） |
| `app/services/token_policy.py`（新） | `TokenChoice` / `TokenPolicy` / `TokenRejected` / `PlaybackAuthError`；`resolve_for_request(policy, local_mode, requested)` 是本地模式规则的唯一定义处；`scope_for(token)` 生成作用域 |
| `app/services/scope.py`（新） | `scoped_key(scope, path)` —— 缓存键前缀的唯一定义处 |
| `app/routes/token_gate.py`（新） | `?access_token=` → `TokenChoice`，`TokenRejected` → 401（`/hls` 与 `/metadata` 共用） |
| `app/utils/log_redaction.py`（新） | 就地打码 `access_token=…` 的 `logging.Filter` |
| `app/services/baiduyun_service.py` | `for_token(token)`；`close()` 对 view 为空操作；删掉 `download_file` 里打印 dlink 的日志 |
| `app/services/cache_service.py` | `get`/`set`/`get_fsid`/`set_fsids` 增加 `scope` 参数，键在此拼接 |
| `app/services/fsid_store.py` | `get`/`set`/`set_many` 增加 `scope`；三个后端统一 `_scope_key(scope, path)` |
| `app/services/segment_source.py` | `YunSource.resolve` / `_load_directory_fsids` 透传 scoped service + scope（`LocalSource` 不变） |
| `app/services/hls_proxy_service.py` | 按 scope 缓存 `YunSource`（保住 `dir_locks` 的去重）；`handle_*` 增加 `access_token`；覆盖模式下 m3u8 走 `private, no-store` |
| `app/services/metadata_service.py` | `get_metadata(path, access_token)` |
| `app/routes/hls.py` / `app/routes/metadata.py` | 解析 query、白名单校验、401 映射 |
| `app/utils/m3u8_parser.py` | `rewrite_m3u8(content, keep_key=False, access_token=None)` + URI 注入 |
| `app/main.py` | 在 `_configure_httpx_log` 旁安装脱敏 Filter；构造 `TokenPolicy` 注入两个服务 |
| `.env.example` / `README.md` / `CLAUDE.md` | 新配置项与语义 |

## 7. 验收清单

1. 无 `access_token` 时，上游调用参数、m3u8 内容、响应头与改造前**完全一致**（用现有测试全部不改也全绿来守住）。
2. `?access_token=T`（T 在白名单）：`/hls/abc/playlist.m3u8` 返回的 m3u8 中**每个** URI 行/URI 属性都带 `access_token=T`；已有 query 的 URI 用 `&` 追加；绝对 URI 不动；响应头 `Cache-Control: private, no-store`。
3. `/hls/abc/seg_0001.ts?access_token=T` → `stream_download` 收到 T。
4. T 不在白名单（含白名单为空）→ `401`，**零上游调用**（`FakeYunService` 调用记录为空断言），响应体不含 T 原文。
5. `?access_token=`（空串）→ 等同未指定。
6. `?access_token=<默认 token>` → 等价于未指定（不注入、默认作用域）。
7. 缓存隔离：同一 yun path 先由 T1 拉取，再由 T2 拉取，T2 必须自己 `list` 一次目录（未命中 T1 的 fsid）。
8. 覆盖 token 上游 `errno -6` → `401` 且 detail 指向「请求传入的 token」；默认 token 同理 → 维持 `500/502`。
9. `/metadata/abc?access_token=T` 用 T 请求上游；非白名单 → `401`。
10. `HTTPX_LOG=true` 时日志不含 token 原文。
11. 本地模式下带任意 `access_token` → 正常读本地，不校验、不报错。
12. `venv/bin/python -m unittest discover -s tests -t . -v` 全绿，且新增用例覆盖 2–11。

## 8. 已知缺口（后续工单，不在本次）

`movie_web/js/play.js` 直接用 `movie_api` 返回的 `playback_url`，它不带 token。所以**浏览器播放页暂时播不了需要覆盖 token 的片子**；带 token 的链接只能由外部构造（Android 深链 / 第三方播放器 / 手工 URL）。补法：`GET /api/movies/{fan_code}?access_token=…` 把它拼进 `playback_url`，`play.html` 再把自身 URL 上的 `access_token` 传给 HLS 地址。

## 9. 实施纪要（代码落地后的差异与已知限制）

代码已落地（`feat/access-token-override`，253 个用例）。与本文最初的差异：

1. **脱敏覆盖到 uvicorn**：本文只写了 `httpx` / `httpcore`，但实测 uvicorn 的 access log 会把完整请求行（含 `?access_token=…`）打出来，且它自带 handler、不经过根 handler。现已一并覆盖 `uvicorn` / `uvicorn.access` / `uvicorn.error`。打码是**就地改 `record`**，不能把参数折成字符串 —— uvicorn 的 `AccessFormatter` 会解包 `record.args` 五元组，否则整行日志会丢失。
2. **默认 token 失效统一回 502**：改造前 `/hls` 是 500（被 `HLSProxyError` 吞掉）、`/metadata` 是 502。现在两者都是 502，并在 detail 里指向「服务端默认 token」。这是有意收敛，不是回归。
3. **token 会 strip 两头空白**：`?access_token=%20T%20` 等价于 `T`，之后仍要过白名单。
4. **流式路径的 401 边界**：分片请求若 fsid 已在缓存里、上游在流式下载时才返回 errno ‑6，此时响应头已发出，只能中断连接（无法改状态码）；冷缓存时因为要先列目录，仍能正常给出 401。
5. **ticket 01 的「测试一行不改」**：`tests/` 里替身（`FakeYunService` / `StubCacheService` / `RecordingFsidStore` / `Boom`）补了新参数，没有放宽任何断言。
6. **`_override_sources` 不淘汰**：条目数受白名单大小约束（配置静态），故不做淘汰。

### 追加（同分支后续）：开放模式 `ALLOW_ANY_ACCESS_TOKEN`

7. **D3 白名单默认关闭的逃生门**：新增 `allow_any_access_token`（默认 `False`）。开启后白名单失效、任何非空 token 都被接受；空值 / 等于默认 token 仍视为未指定；缓存作用域隔离不变。
8. **风险告知的三处落点**：`.env.example` 开关旁边、README 的风险段（含适用前提：localhost / 内网 / 自有鉴权拦在前面）、启动时的 `WARNING`。`/health` **不**暴露这个状态 —— 它是公开端点，不该把「本服务是开放代理」告诉未授权的人。
9. **隐藏上限消失带来的额外修正**：内存里的覆盖 token 内容源改为 LRU（`MAX_OVERRIDE_SOURCES = 32`），否则开放模式下任意请求都能把这个字典撑大；驱逐只丢失目录锁。磁盘侧的内容缓存与 fsid 缓存条目由 TTL 回收，不另设上限。

## 10. 风险

- 覆盖 token 会出现在 m3u8 响应体、分片 URL、浏览器历史里。缓解 = D6；彻底避免需要 header/cookie 载体，与 D1 的播放器兼容性冲突。
- 每个新覆盖 token 都会在磁盘 / Redis 里起一套缓存，长期可能累积。缓解：目前由白名单限定数量上限。
