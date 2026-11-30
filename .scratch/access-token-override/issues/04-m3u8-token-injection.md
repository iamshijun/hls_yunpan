# 04: m3u8 注入，让覆盖 token 真的能播完一集

**What to build:** 用覆盖 token 取回的 playlist，里每一条 URI 都自带同一个 token，播放器据此取分片，因此能连续播完整片。不带参数时 playlist 内容逐字节不变。覆盖模式下 playlist 不允许被中间层缓存。

**Blocked by:** 03（覆盖 token 打通）

**Status:** resolved

- [ ] playlist 的 URI 行（分片行与变体行）以及 `#EXT-X-MAP` / `#EXT-X-MEDIA` / `#EXT-X-I-FRAME-STREAM-INF` 里的 URI 都带上 token
- [ ] URI 本已带查询串时用 `&` 追加，不带时用 `?`
- [ ] 绝对 `http(s)://` URI 原样不动
- [ ] 覆盖模式下 playlist 响应头为 `private, no-store`；分片响应头维持现状
- [ ] 不带参数时 playlist 响应体与响应头都与改造前一致
- [ ] 端到端：播放器用覆盖 token 连续取完整个 playlist 的所有分片
