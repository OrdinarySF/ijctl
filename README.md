# ijctl

**English** · [简体中文](README.zh-CN.md)

**Find direct calls to Java and Kotlin methods in production code.** Give ijctl a signature and get file paths and line numbers. IntelliJ Server resolves overloads and calls across modules and languages, without opening IntelliJ IDEA.

The **source build** supports Maven, Gradle JVM and IntelliJ IDEA (JPS) projects on **macOS (Apple silicon)**. The [v0.0.1 release](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1) on GitHub and npm supports Maven and Java only. For Gradle, JPS or Kotlin, [build from source](#building-from-source) and use `out/debug/ijctl` instead. Other platforms have thin clients only. ijctl is an independent project, not a JetBrains product.

Further reading (in Chinese): [Installation and licensing](docs/INSTALL.md) · [Building and testing](docs/DEVELOPMENT.md) · [Changelog](CHANGELOG.md)

## Installation

Both options install **v0.0.1**, the same native executable signed with a Developer ID and notarized by Apple.

**Direct download:** Get the archive and `SHA256SUMS` from the [GitHub release](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1). Follow the [installation guide](docs/INSTALL.md#macos-arm64单文件分析版) to verify the checksum and signature and add `ijctl` to your `PATH`. No Node.js installation is required.

**npm:** With a native ARM64 build of Node.js, install [@wahr/ijctl](https://www.npmjs.com/package/@wahr/ijctl). The command is `ijctl`:

```sh
npm install -g @wahr/ijctl@0.0.1
ijctl --version
```

To remove the npm installation, use `npm uninstall -g @wahr/ijctl`.

## Your first query

In a trusted project, replace the example with a method declared in your code:

```sh
ijctl refs 'UserService#getUser(Long)'
```

You don't need to run `ijctl start` first. The first query checks your environment, imports the project, and builds an index. This can take a few minutes. Subsequent queries reuse the project's background process and persistent index.

- **A valid IntelliJ Server license is required.** The executable includes ijctl's own daemon, not the JetBrains engine. If the engine is missing, ijctl asks before downloading it from JetBrains. Downloading or installing it means you accept the [JetBrains User Agreement](https://www.jetbrains.com/legal/docs/toolbox/user/2.0/).
- **Only import trusted projects.** Imports can execute Maven extensions or Gradle build scripts and send dependency coordinates to remote repositories, even with `--json`. Maven uses its own settings and repository. Gradle uses a private cache per project and may download a distribution.
- Prebuilt releases don't require just, Rust, Python, or the Kotlin compiler. See the [installation guide](docs/INSTALL.md) for details.

## Reading the results

```sh
ijctl refs 'UserService#getUser'                         # Omit parameters if the name is unambiguous
ijctl refs 'UserService#getUser()'                       # Select the zero-argument overload
ijctl --json refs 'com.example.UserService#getUser(java.lang.Long)'
```

If a class or method name is ambiguous, ijctl lists candidate signatures instead of guessing. It matches erased JVM parameter types.

For example, if `demo.Target` declares `fun ping(i: Int)`, the source build accepts `Target#ping(Int)` or `Target#ping(int)` and returns `demo.Target#ping(int)`. For a top-level function in `Calls.kt`, use the JVM class name, typically `CallsKt#invokeIt()`. Java and Kotlin callers appear in the same result.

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
| `ijctl refresh src/main/java/example/User.java` | Sync a known source file using its project-relative path. The source build also accepts `.kt` files. |
| `ijctl stop` | Stop the current project's daemon and wait for it to flush the index to disk. |
| `ijctl uninstall --dry-run` | Preview removal of a manually installed executable and managed state for **all projects** under the current `IJCTL_HOME`. Omit `--dry-run` to confirm interactively. |

All commands above support `--json`. JSON mode never prompts or opens a sign-in page. Complete the initial sign-in in an interactive terminal before using ijctl in scripts.

Exit codes: `0` success (including zero matches), `1` analysis failed, `2` invalid usage, `3` environment, startup, licensing, or communication error.

## Projects and indexes

ijctl searches upward for the project root, stopping at a Git boundary. Set `IJCTL_PROJECT` to an absolute directory to select a root explicitly.

- **Maven:** Use a `pom.xml` with explicitly declared modules. With v0.0.1, only Java source files are indexed, so calls from Kotlin are missing in mixed projects.
- **Gradle (source build):** Use `settings.gradle[.kts]` or `build.gradle[.kts]`. IntelliJ Server imports the build, including subprojects. The snapshot includes build scripts, wrapper properties and the standard version catalog, not `gradlew`, its JAR, or `gradle.properties`. Projects that depend on omitted files may fail to import.
- **IntelliJ IDEA / JPS (source build):** For projects without a Maven or Gradle build, ijctl reads `.idea/modules.xml`, the project SDK in `.idea/misc.xml` and the declared `.iml` files. Use in-project source folders under `src/` or `test/`. The module model determines which calls are in tests.
- **Maven and Gradle source roots:** The source build indexes `.java` and `.kt` files under `src/main/{java,kotlin}` and `src/test/{java,kotlin}`.
- **Query scope:** Test calls and method references such as `target::ping` are excluded from `locations`. Bazel, Android, Kotlin Multiplatform, generated code and other source layouts are outside this scope.
- **Updates:** Each project has its own snapshot, logs and index under `~/.ijctl/projects/` by default. The next query picks up edits to existing files. After adding, deleting or renaming files, or changing build configuration, the SDK or dependencies, run `ijctl stop` before querying again.
- **Lifecycle:** The daemon exits after 15 minutes of inactivity by default. Uninstalling ijctl leaves your checkout, IntelliJ Server, JetBrains license and user repositories intact.

## Building from source

[just](https://just.systems/) runs Cargo and `kotlinc`. The build doesn't depend on a Gradle cache. Set up the toolchain as described in the [development guide](docs/DEVELOPMENT.md), then run:

```sh
just check      # Check the Rust client and build policies without IntelliJ Server
just ci         # Run local CI tests, including launcher tests on macOS ARM64, without a JVM
just build      # Build out/debug/ijctl for development on Apple silicon
just release    # Verify and test out/release/ijctl, then package it in out/candidate/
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
