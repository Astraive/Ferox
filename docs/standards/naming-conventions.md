# Ferox naming conventions

Ferox is the Linux distribution and OS-management repository. Follow Linux and upstream conventions at integration boundaries.

## Paths and filenames

- Use lowercase kebab-case for the repository slug (`ferox`), ordinary directories (`system-config/`), and documentation files (`profile-specification.md`).
- Keep conventional entry-point names such as `README.md`, `AGENTS.md`, `LICENSE`, and `Cargo.toml`. Use kebab-case for scripts and configuration filenames unless the tool requires a fixed name.
- Use slash-separated branch names with kebab-case segments, such as `codex/system-config`; follow the existing repository commit convention. Avoid paths that differ only by case.

## Rust and system code

| Entity | Convention | Example |
| --- | --- | --- |
| Rust crate | kebab-case | `ferox-core` |
| Rust module, module directory, source file | snake_case | `profile_loader`, `profile_loader/`, `profile_loader.rs` |
| Struct, enum, variant, trait, type alias, generic parameter | PascalCase | `SystemProfile`, `ProfileProvider`, `T` |
| Function, method, field, variable, macro | snake_case | `load_profile()`, `default_profile` |
| Constant, static, environment variable | SCREAMING_SNAKE_CASE | `MAX_RETRIES`, `GLOBAL_REGISTRY`, `FEROX_CACHE_DIR` |
| Lifetime | lowercase | `'a`, `'ctx` |
| Cargo feature and CLI flag | kebab-case | `native-backend`, `--dry-run` |
| Database table and column | snake_case | `installed_profiles`, `created_at` |
| CLI subcommand and API path segment | kebab-case | `apply-profile`, `/api/system-config` |
| Event or telemetry identifier | dot.case | `ferox.profile.applied` |
| Namespaced resource ID | colon-separated | `ferox:profile:gaming-performance` |

Cargo package names can contain hyphens; Rust imports use the underscore form where applicable. Use C or C++ where Linux integration requires it, following the upstream or local code’s conventions.

## Project-specific names

- Use lowercase for `ferox`, `feroxctl`, and `feroxd`; use descriptive systemd units such as `ferox-update.service`.
- Follow Linux path conventions: `/etc/ferox/system.toml`, `/usr/share/ferox/`, `/var/lib/ferox/`, `/var/cache/ferox/`, and `/run/ferox/`.
- Use kebab-case for all 67 optional profile identifiers, such as `gaming-performance`, `software-development`, and `minimal-desktop`. Use `FEROX_PROFILE` for an environment variable and `default_profile` for a TOML key.
- ISO filename example: `ferox-1.0.0-x86_64.iso`; use the canonical architecture token as supplied.
- Proposed layout examples: `crates/ferox-core/`, `crates/ferox-cli/`, `crates/ferox-daemon/`, `crates/ferox-installer/`, `crates/ferox-profiles/`, `profiles/`, `systemd/`, `scripts/build-iso.sh`, and `configs/system-defaults.toml`.

## Compatibility and verification

Use snake_case for Rust fields and TOML keys (for example, `default_profile`). Use camelCase for new JSON fields and TypeScript interfaces where applicable. Convert at the serialization boundary and test the serialized keys. Use format-specific types or adapters if TOML and JSON require different spellings. Preserve existing flags, properties, endpoints, and identifiers unless the change includes a coordinated migration.

Run the repository’s configured checks. Use rustfmt and Clippy for Rust, and shell checks where configured. Verify exact case in links and imports.

Examples illustrate conventions and proposed layouts, not current implementation or support.
