# 05: 覆盖 token 的鉴权失败语义

**What to build:** 凭证过期或无效时，报错要指向对的人。覆盖 token 失效 → 401，提示指向「请求传入的 token」；默认 token 失效 → 维持现有 500/502 语义，提示指向「服务端默认 token」。两种情况都不回显凭证。

**Blocked by:** 03（覆盖 token 打通）

**Status:** resolved

- [ ] 覆盖 token 被上游判为鉴权失败 → 401，提示指向请求传入的 token
- [ ] 默认 token 被上游判为鉴权失败 → 维持 500/502，提示指向服务端默认 token
- [ ] 未配置默认 token 时，报错文案不能声称「默认 token 失效」
- [ ] 两种响应与日志都不含 token 原文
