# 06: `/metadata` 与 `/hls` 同账号视角

**What to build:** `/metadata/abc?access_token=T` 用 T 查上游，与 `/hls` 保持同一个账号视角，避免元数据来自账号 A、分片来自账号 B。非白名单 token → 401；不带参数时行为不变。

**Blocked by:** 03（覆盖 token 打通）

**Status:** resolved

- [ ] 覆盖 token 一路传到 metadata 的上游搜索与下载
- [ ] 非白名单 token → 401，零上游调用
- [ ] 不带参数时行为与改造前一致（含 404 / 502 的既有语义）
- [ ] 元数据读取与 fsid / 内容缓存的作用域与 `/hls` 一致
