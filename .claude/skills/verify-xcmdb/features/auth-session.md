# Login and session

Users log in with username and password; the SPA keeps the access token in memory and renews it with an httpOnly refresh cookie.

## Sub-features

- `auth.required`: every `/api/v1` call without a token is 401 `application/problem+json`.
- `auth.login`: login returns `{access}` and sets `xcmdb_refresh` (HttpOnly, path `/api/v1/auth/`).
- `auth.rotate`: refresh returns a new cookie; the old refresh is refused afterwards, also under concurrency.
- `auth.throttle`: more than 10 failed logins a minute from one client is 429, across all gunicorn workers.

## How to get to it (user POV)

Login page `/login` (form or 以示範角色試用 buttons); reloading any page triggers a silent refresh; 登出 in the header.

## Driving it with verify_api.py and curl

Preconditions: baseline.

- Unauthenticated: `GET /api/v1/resources` → 401 problem+json.
- Rotate: login `ops`, `POST /api/v1/auth/refresh` → 200 with a new cookie; replay the old cookie → 401.
- Throttle: 12 × `POST /api/v1/auth/login` with a wrong password through nginx, varying `X-Forwarded-For` → the 11th is 429.

## Gotchas

- nginx overwrites `X-Forwarded-For`; Django trusts it only for `NUM_PROXIES` hops (compose sets 1). Hitting gunicorn directly with `NUM_PROXIES=1` is not a supported deployment.
- Throttle counters are in the database cache table (`createcachetable` runs in the entrypoint). A run of the throttle check blocks that IP's logins for a minute.
