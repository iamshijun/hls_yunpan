# 02: 凭证脱敏（prefactor，独立加固）

**What to build:** 服务端日志里再也看不到网盘凭证 —— 下载链接不再被打印；httpx / httpcore 的请求日志统一把凭证参数打码。开 `HTTPX_LOG=true` 排障时，日志可以安全外发。这条与覆盖 token 无关，今天的默认 token 同样在漏。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [ ] 下载文件时不再把带凭证的下载链接写进日志
- [ ] `HTTPX_LOG=true` 时，任何日志行里的 `access_token=<值>` 都被替换为 `access_token=***`
- [ ] 脱敏对 httpx / httpcore 两个 logger 都生效，且不影响其它日志内容
- [ ] 用例覆盖「开日志 → 抓记录 → 断言不含凭证原文」
