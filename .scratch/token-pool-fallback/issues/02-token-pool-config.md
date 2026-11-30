# 02: token 池配置与冷却

**What to build:** 配置里能放一条**有序**的 token 列表，第一个是默认 token；两个都配置时以新列表为准并提示旧配置被忽略。池里的 token 自动获得「可被点名借用」的资格（否则注入到分片 URL 上的池 token 会被闸门拦下）。失效与超时按两档冷却。

**Blocked by:** None (can start immediately)

**Status:** resolved

- [ ] `ACCESS_TOKENS` 解析为有序、去重、无空项的列表；为空时回退到 `ACCESS_TOKEN`
- [ ] 两者都配置时以 `ACCESS_TOKENS` 为准，启动打 warning
- [ ] 池为空时启动打 warning
- [ ] 池 token 无需出现在 `ALLOWED_ACCESS_TOKENS` 里也能通过闸门
- [ ] 凭证失效冷却 10 分钟、超时/其他上游错误冷却 60 秒；冷却中的 token 不出现在探测顺序里
- [ ] 冷却只在进入时打一次 warning，不刷屏
