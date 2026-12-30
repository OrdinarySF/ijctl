# Local development. Only the optional build-cached recipe uses unstable just features.
default:
    @just --list

# Keep Cargo's local intermediates out of the source and artifact directories.
export CARGO_TARGET_DIR := env("CARGO_TARGET_DIR", justfile_directory() / ".work/target")

python := if os() == "windows" { "python" } else { "python3" }

_work:
    @mkdir -p -m 700 .work

# Standalone development binary: out/debug/ijctl.
build:
    @./build --dev

# Opt in to just's content cache while iterating on unreviewed Kotlin changes.
build-cached:
    @./build --dev-cached

# Force compilation and produce the candidate daemon lock for review.
daemon:
    @./build --jar-only

# Thin client only: out/client/debug/ijctl.
cli:
    {{ python }} -B -m tools.client

# Verify out/release/ijctl and package it in out/candidate/.
release:
    @./build --standalone

alias package := release

fmt:
    cargo fmt --manifest-path cli/Cargo.toml

fmt-check:
    cargo fmt --manifest-path cli/Cargo.toml --check

lint: _work
    cargo clippy --manifest-path cli/Cargo.toml --locked --offline --all-targets -- -D warnings

test: _work
    cargo test --manifest-path cli/Cargo.toml --locked --offline --release --all-targets
    {{ python }} -B -m unittest discover -s test

check: fmt-check lint test

# Local equivalent of the test workflow on this host; never produce release artifacts.
ci: fmt-check
    {{ python }} -B -m unittest discover -s test
    {{ python }} -B -m test.ci

cross-check:
    @./cross-check

# Integration suites require a licensed engine and network access.
integration: release
    {{ python }} -B -m test.standalone

integration-online: release
    {{ python }} -B -m test.standalone --online

# Native Gradle, Maven and JPS imports, Java/Kotlin calls (uses JDK 17).
integration-jvm: release
    {{ python }} -B -m test.jvm
