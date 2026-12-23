# Public entry point

The [primary CloudFlow origin](https://35-154-47-31.sslip.io/) serves the frontend and API. The [legacy Vercel URL](https://cloud-flow-virid.vercel.app/) returns a project-level HTTP 307 redirect to the primary origin.

The Vercel CDN routing rules preserve paths and query strings, with the existing API rewrite first and the catch-all browser redirect second. Project-level routing rules run before deployment-level routes, so routine Git deployments do not override this routing. The current API rewrite remains enabled for compatibility.

Use the dashboard's Test Rules and History before making changes. Check the root, a nested path and query parameters, and confirm the legacy API endpoint `/api/v1/auth/me` returns 401 without credentials. Follow the browser redirect and confirm the destination returns 200. Browser sessions are origin-scoped, so users may need to sign in again.

To move to a different host, update both destinations only after the new HTTPS origin is healthy. Retain the previous routing version for rollback.

[Vercel project routing rules](https://vercel.com/docs/routing/project-routing-rules)
