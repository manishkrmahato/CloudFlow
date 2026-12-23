# Secure ingress

Caddy terminates HTTPS and replaces the client address header with the connecting peer's address. Nginx accepts that header only from the verified Docker gateway and forwards the resulting address to FastAPI. FastAPI trusts only the configured Nginx peer. Keep the frontend bound to loopback, and block direct public access to the API and database.

The [Caddyfile](Caddyfile.example) and [Nginx example](nginx.conf.example) illustrate this chain. Replace the hostname and gateway with your actual values. Confirm that spoofed headers are ignored and that the client address remains correct through the proxy. The Nginx API route disables retries of writes.

Use a restricted runtime database role and a separate migration role. Apply the [runtime grants](runtime-grants.sql.example) after migrating. Test authentication, uploads, job claims, retries and signed downloads before making the application public. Keep the previous proxy configuration and images available for rollback.
