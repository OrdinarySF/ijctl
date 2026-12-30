# ijctl

**English** · [简体中文](README.zh-CN.md)

Find **direct calls to a Java method in production code** from your terminal. Give ijctl a method signature and it returns file paths and line numbers. It uses IntelliJ Server's PSI and project indexes to distinguish overloads and methods with the same name across modules, without opening IntelliJ IDEA.

The [v0.0.1 standalone release](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1) runs on **macOS (Apple silicon)** and analyzes **Java projects built with Maven**. Other platforms have thin clients only and cannot analyze projects on their own. ijctl is an independent project, not a JetBrains product.

Further reading (in Chinese): [Installation and licensing](docs/INSTALL.md) · [Building and testing](docs/DEVELOPMENT.md) · [Changelog](CHANGELOG.md)

## Installation

Choose one of the following methods. Both provide the same native executable, signed with a Developer ID and notarized by Apple.

**Direct download:** Get the archive and `SHA256SUMS` from the [GitHub release](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1). Follow the [installation guide](docs/INSTALL.md#macos-arm64单文件分析版) to verify the checksum and signature and add `ijctl` to your `PATH`. No Node.js installation is required.

**npm:** With a native ARM64 build of Node.js, install [@wahr/ijctl](https://www.npmjs.com/package/@wahr/ijctl). The command is `ijctl`:

```sh
npm install -g @wahr/ijctl@0.0.1
ijctl --version
```

To remove the npm installation, use `npm uninstall -g @wahr/ijctl`.

## Your first query

In a trusted Maven project, replace the example with a method declared in your project:

```sh
ijctl refs 'UserService#getUser(Long)'
```

You don't need to run `ijctl start` first. The first query checks your environment, imports the project, and builds an index. This can take a few minutes. Subsequent queries reuse the project's background process and persistent index.

- **A valid IntelliJ Server license is required.** The executable includes ijctl's own daemon, not the JetBrains engine. If the engine is missing, ijctl asks before downloading it from JetBrains. Downloading or installing it means you accept the [JetBrains User Agreement](https://www.jetbrains.com/legal/docs/toolbox/user/2.0/).
- **Maven imports use the network by default.** ijctl can install Maven if needed. Maven uses its own settings and local repository. Remote repositories may receive dependency coordinates, and Maven extensions can execute code. Only analyze projects you trust.
- Prebuilt releases don't require just, Rust, Python, or the Kotlin compiler. See the [installation guide](docs/INSTALL.md) for details.

## Reading the results

```sh
ijctl refs 'UserService#getUser'                         # Omit parameters if the name is unambiguous
ijctl refs 'UserService#getUser()'                       # Select the zero-argument overload
ijctl --json refs 'com.example.UserService#getUser(java.lang.Long)'
```

If a class or method name is ambiguous, ijctl lists candidate signatures instead of guessing. It matches parameter types after Java type erasure.

| JSON field | Meaning |
|---|---|
| `symbol` | The fully qualified signature of the resolved method. |
| `raw` | The total number of references IntelliJ found before filtering. This can include references in tests and references that aren't calls. |
| `locations` | Direct calls in production code that resolve to the target method, as `relative/path:line`. Line numbers start at 1. Two calls on the same line produce two entries. |

These are static call sites, not a list of implementations or a runtime call graph.

## Commands

| Command | What it does |
|---|---|
| `ijctl refs 'Class#method(Type)'` | Find calls to a method declared in the project. Starts the daemon if needed. |
| `ijctl start` | Import the project or restore its index before the first query. |
| `ijctl status` | Show the current project's process and index status without starting the daemon. |
| `ijctl refresh src/main/java/example/User.java` | Notify the indexer of a change to a known Java file. Use a path relative to the project root. |
| `ijctl stop` | Stop the current project's daemon and wait for it to flush the index to disk. |
| `ijctl uninstall --dry-run` | Preview removal of a manually installed executable and managed state for **all projects** under the current `IJCTL_HOME`. Omit `--dry-run` to confirm interactively. |

All commands above support `--json`. JSON mode never prompts or opens a sign-in page. Complete the initial sign-in in an interactive terminal before using ijctl in scripts.

Exit codes: `0` success (including zero matches), `1` analysis failed, `2` invalid usage, `3` environment, startup, licensing, or communication error.

## Projects and indexes

- ijctl searches upward from the current directory for the Maven root. Set `IJCTL_PROJECT` to an absolute path to override it. It supports explicitly declared Maven modules and the standard `src/main/java` and `src/test/java` source roots.
- Each project has its own source snapshot, logs, and index under `~/.ijctl/projects/` by default. The next query picks up edits to existing Java files. After adding, deleting, or renaming files, or changing a POM, the SDK, or dependencies, run `ijctl stop` before querying again.
- The daemon exits after 15 minutes of inactivity by default. Uninstalling ijctl leaves your project, IntelliJ Server, JetBrains license, and Maven repository intact.
- This release doesn't support Gradle, Bazel, Kotlin source queries, generated code, or custom source roots. It doesn't run project tests or report compiler diagnostics.

## Building from source

[just](https://just.systems/) runs Cargo and `kotlinc`. The build doesn't depend on a Gradle cache. Set up the toolchain as described in the [development guide](docs/DEVELOPMENT.md), then run:

```sh
just check      # Check the Rust client and build policies without IntelliJ Server
just ci         # Run local CI tests, including launcher tests on macOS ARM64, without a JVM
just build      # Build out/debug/ijctl for development on Apple silicon
just release    # Verify the reviewed daemon, test, and package locally without publishing
```

## Repository layout

| Path | Contents |
|---|---|
| [cli/](cli/) | Rust CLI, installation, sign-in prompts, process management, and local communication |
| [daemon/](daemon/) | Kotlin daemon, project snapshots, IntelliJ workspace, indexing, and PSI queries |
| [test/](test/) · [cli/tests/](cli/tests/) | Integration tests with IntelliJ Server, packaging checks, and client protocol tests |
| [justfile](justfile) · [build](build) · [tools/](tools/) · [cross-check](cross-check) | Build, cross-platform validation, and packaging tools |
| [docs/](docs/) | Installation, development, [release candidate delivery](docs/delivery.md), and limitations (in Chinese) |

## License

The ijctl source code, including the Rust CLI and Kotlin daemon, is licensed under the [Apache License 2.0](LICENSE) (`Apache-2.0`).

Third-party dependencies retain their own licenses. See the [third-party notices](THIRD_PARTY_NOTICES.md). ijctl does not distribute IntelliJ Server or JetBrains Runtime. Their use is subject to the [JetBrains User Agreement](https://www.jetbrains.com/legal/docs/toolbox/user/2.0/) and applicable subscription terms.
