# 01: 缓存作用域参数化（prefactor，零行为变化）

**What to build:** 内容缓存与 fsid 缓存的 key 构造接受一个「token 作用域」参数；空作用域时 key 与今天**完全相同**，现有磁盘 / Redis 缓存不因后续改造整片失效。这一层先就位，覆盖 token 的票才不用同时动缓存与凭证两条线。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [ ] 内容缓存与 fsid 缓存的读写都接受作用域参数，三个 fsid 后端（内存 / 磁盘 / Redis）行为一致
- [ ] 空作用域下生成的 key 与改造前逐字节相同，现有缓存文件仍然命中
- [ ] 不同作用域对同一 path 的缓存互不可见
- [ ] 原有测试用例一行不改即全绿
