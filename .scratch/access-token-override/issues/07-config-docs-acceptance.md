# 07: 配置项、文档与全量验收

**What to build:** 新配置项与它的四条语义被写进文档，下一个人不用读代码就知道：覆盖能力默认关闭、本地模式忽略该参数、缓存按 token 作用域隔离、浏览器播放页暂不支持覆盖 token。spec §7 的验收清单逐条跑通。

**Blocked by:** 04（m3u8 注入）、05（鉴权语义）、06（metadata 同账号）

**Status:** resolved

- [ ] `.env.example` 记录 `ALLOWED_ACCESS_TOKENS` 及其为空时的语义
- [ ] README / CLAUDE.md 说明播放链接的 `access_token` 参数、白名单、作用域隔离、本地模式行为
- [ ] 文档明确「浏览器播放页暂不支持」这一已知缺口
- [ ] spec §7 的 12 条验收清单逐条通过
- [ ] 全量测试套件绿
