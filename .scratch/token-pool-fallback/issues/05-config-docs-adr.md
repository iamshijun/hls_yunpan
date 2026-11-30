# 05: 配置、文档与 ADR

**What to build:** 让下一个人不用读代码就知道：池的顺序就是优先级、默认 token 是第一个、显式 token 会关掉探测、探测失败的代价（API 放大与新鲜度窗口）以及「公网实例不要开探测」的理由。

**Blocked by:** 03（playlist 探测）、04（metadata 探测）

**Status:** resolved

- [ ] `.env.example` 记录 `ACCESS_TOKENS` 与 `ACCESS_TOKEN` 的优先级
- [ ] README 写清顺序即优先级、显式 token 不探测、探测成本与新鲜度窗口
- [ ] CLAUDE.md 记录池的语义与探测发生在哪一层
- [ ] `docs/adr/0002-token-pool-fallback.md` 记录：为何用有序列表、为何只探测 playlist/metadata、为何负向缓存用内存标记、冷却为何分两档
- [ ] spec §8 的验收清单逐条通过；全量测试绿
