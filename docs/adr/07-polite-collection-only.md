# Polite collection only

**Enacted:** 2026-12-05

**Area:** `sources`

| Decision | Reason |
| --- | --- |
| Every request carries the User-Agent `apply-pipeline/0.1 (+https://github.com/sscarw/apply-pipeline-v2)`, at least 4 seconds apart per host, and follows each site's robots.txt. | Sites can see who we are and reach us, and we cost them almost nothing. |
| A 401, 403, 429 or Cloudflare challenge stops that source for the run. We never use proxies, captcha solving, browser or TLS impersonation. | Getting past a site that refuses us is not acceptable, whatever it would add. work.ua and robota.ua stay off for this reason; a user can still paste a vacancy from them. |
| A source states what it may and may not do in its module docstring, checked on the date written there. | The next person changing an adapter sees the site's rules before touching it. |
