# Zero-cost operating envelope

Target recurring cost is INR 0. No account billing settings or provider quotas
were changed or independently attested. These are planning limits, not usage
measurements. Use the personal demo only. Do not enable overages or trials.

| Service and source | Intended load and constraints | Data and failure policy |
| --- | --- | --- |
| [Vercel Hobby](https://vercel.com/docs/plans/hobby) | Static portfolio only. Assume 1,000 visits at 1 MB each, about 1 GB against 100 GB fast transfer. [Terms](https://vercel.com/legal/terms) restrict Hobby to personal or noncommercial use. | Public assets only. Provider may retain or reuse content. Pause publication at limits. |
| [Render Free](https://render.com/docs/free) | One scanner, at most 744 running hours in a 31-day month against 750 shared workspace hours. Sleeps after 15 idle minutes. No uptime promise. | Ephemeral disk. No secrets in logs. Stop before bandwidth or build allowances run out. Never use keep-alive traffic. |
| [Gemini](https://ai.google.dev/gemini-api/docs/rate-limits) | Zero calls. Project limits must be verified in AI Studio. Application ceilings are independent of provider allowances. | [Free inputs can be reviewed and used for improvement](https://ai.google.dev/gemini-api/terms). No sensitive content. Keep disabled and return deterministic evidence. |
| [Turnstile](https://developers.cloudflare.com/turnstile/plans/) | Zero active widgets provisioned here. Free plan allows 20 widgets and unlimited challenges. | Seven-day analytics lookback. No verification means no privileged access. |
| [GitHub Actions](https://docs.github.com/en/billing/concepts/product-billing/github-actions) | Standard public-repository runners only. Assume ten workflow runs per month. No paid runners or scheduled traffic. | Keep logs free of secrets and avoid unnecessary artifacts. Stop if repository visibility or plan changes. |
| PostgreSQL and Redis | No new hosted services. Local disposable databases only. Free Render Postgres expires after 30 days. | No durable public quota store approved. No public AI or shared workers. |

Before any commercial release verify each provider's data processing terms,
log retention, workspace consumption and billing controls. Unconfirmed
commercial rights or retention periods block that use. No paid fallback.
