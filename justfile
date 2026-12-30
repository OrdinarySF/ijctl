# Local development. Only the optional build-cached recipe uses unstable just features.
default:
    @just --list

# Standalone development binary, never a release candidate.
build:
    @./build --dev

# Opt in to just's content cache while iterating on unreviewed Kotlin changes.
build-cached:
    @./build --dev-cached

# Force compilation and produce the candidate daemon lock for review.
daemon:
    @./build --jar-only

# Build only the Rust client, without Kotlin or a local engine.
cli:
    cargo build --manifest-path cli/Cargo.toml --locked --offline

# Verify, test and package the macOS ARM64 standalone executable.
release:
    @./build --standalone

alias package := release

fmt:
    cargo fmt --manifest-path cli/Cargo.toml

fmt-check:
    cargo fmt --manifest-path cli/Cargo.toml --check

lint:
    cargo clippy --manifest-path cli/Cargo.toml --locked --offline --all-targets -- -D warnings

test:
    cargo test --manifest-path cli/Cargo.toml --locked --offline --release --all-targets
    python3 -B -m unittest discover -s test

check: fmt-check lint test

# Local equivalent of the test workflow on this host; never produce release artifacts.
ci: fmt-check
    python3 -B -m unittest discover -s test
    python3 -B -m test.ci

cross-check:
    @./cross-check

# Both integration suites require a licensed engine and Maven Central access.
integration: release
    python3 -B -m test.standalone

integration-online: release
    python3 -B -m test.standalone --online
