# Design system pin

- Package: `@yasora/design-system` **v0.2.0** (YasNava Optical Glass base, per-product accent)
- Tag `v0.2.0`, handoff commit `120553b` (handoff text cites `7ef7879`), repo `Yasora-Labs/Yasora-Design-System`
- Product: `data-product="yasguard"` (green accent, `src/css/products.css`)

YasGuard currently ships no web UI (CLI + MCP server only), so there are no tokens or theme to swap and no UI for the unslop pass to change. CLI commands, exit codes, local-first storage and plain-text/JSON output are unchanged.

When a dashboard/status view is added: consume the v0.2.0 tokens and `.yas-table`, `.yas-badge--*`, `.yas-card`, `.yas-nav`, `.yas-state`; no local token sheet or custom icons; only the five controlled overrides in `yasora.overrides.css`, checked with `node $YDS_DIR/scripts/lint-overrides.mjs yasora.overrides.css`; verify dark/light, LTR/RTL, reduced motion and WCAG AA contrast.
