# Rack elevation

A 42U rack drawn top-down; users rack devices of their own lines into free U.

## Sub-features

- `rack.mask`: devices outside the caller's scope show as 已佔用（不在你的範圍）with no name or id.
- `rack.clash`: placing on a taken U is a field error that names no device; the database exclusion constraint backs it up.
- `rack.place`: ops racks a 支付 server at a free U and sees it in the elevation.
- `rack.unrack`: 下架 removes it from the rack; admin can delete it.

## How to get to it (user POV)

機房與機櫃 → 台北內湖 A01 → click an empty U.

## Driving it with verify_api.py and Playwright

Preconditions: baseline; the seed keeps U41–U42 of every rack free.

- `GET /api/v1/racks/<A01>/elevation` as ops → masked units have `name` and `device` null.
- `POST /api/v1/devices` at a masked U → 400 with `errors.u_start`.
- `POST /api/v1/devices` at U41 → 201; elevation shows `verify-rack-41`; ops `DELETE` → 403; admin `DELETE` → 204.
- e2e `…can rack a server` → screenshots `ops-rack-masked.png`, `ops-rack-after-racking.png`.

## Gotchas

- U numbers count from the bottom (U1) while the drawing is top-down; the grid row is `height - top + 1`.
