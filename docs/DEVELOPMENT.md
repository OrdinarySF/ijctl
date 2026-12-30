# 从源码构建和验证 ijctl

普通用户只需预编译的 `ijctl`，见[安装说明](INSTALL.md)。以下命令从仓库根目录执行。[justfile](../justfile) 负责调度，Rust 使用 Cargo，Daemon 使用官方 `kotlinc`。Python 负责沙箱、引擎 Classpath、打包与验证。**无需 Gradle、Maven 或它们的依赖缓存来编译 ijctl。**

## 先检查客户端

准备 [just](https://just.systems/)、Rust / Cargo 1.89+（CI 固定 1.98.1，含 rustfmt、Clippy）和 Python 3.9+。本地构建不主动下载工具或依赖。如果本机缺少锁定的 crate 且允许联网，先执行 `cargo fetch --manifest-path cli/Cargo.toml --locked`。

```sh
just                   # 列出命令
just check             # 格式检查、Clippy、薄客户端测试、Python 构建与打包策略测试
just ci                # 本机 CI：另含冒烟测试；macOS ARM64 也检查和测试独立版启动器
just cli               # Rust 薄客户端：out/client/debug/ijctl
just cross-check       # 离线交叉检查，不代表各平台实际运行
```

这些操作无需 Kotlin 或商业引擎。直接执行 Cargo 命令也默认构建薄客户端。`just fmt` 会改写 Rust 源文件；`just fmt-check` 只检查。Unix 兼容入口 `./build --cli-only` 会先测试，再构建 release 薄客户端。

### 构建产物

项目构建命令统一输出到 `out/`。薄客户端不会覆盖独立分析版，仓库根目录不再生成可执行文件。Windows 客户端的文件名为 `ijctl.exe`。

| 命令 | 产物 |
|---|---|
| `just build` / `just build-cached` | `out/debug/ijctl` |
| `just release` / `just package` | `out/release/ijctl` 和 `out/candidate/` 下的候选包及许可文件 |
| `just cli` / `./build --cli-only` | 分别为 `out/client/debug/ijctl`、`out/client/release/ijctl` |
| `just daemon` | `out/daemon/ijctl-daemon.jar` 和同目录的候选锁 `ijctl-daemon.lock` |
| `just cross-check` | `out/cross-check.json`；`./cross-check --package` 另生成 `out/preview/<Rust 版本>/` |

`.work/` 用于编译缓存、临时文件和隔离测试，不是交付目录。更新旧工作区时，已审核且与 `tools/daemon.lock` 匹配的 JAR 可从原 `.work/` 移到 `out/daemon/` 继续使用；没有 JAR 时按下文重新构建。

### 在本机复现测试 CI

`just ci` 运行格式检查、Python 测试和[本机 CLI 测试](../test/ci.py)，默认选择 Rust 宿主目标。GitHub 上 Linux 和 Windows 各有 x86_64、ARM64 两个任务。要复现其中的 CLI 部分，先准备对应架构的工具链、目标标准库和锁定的 crate，再在**匹配的机器**上执行一条命令：

| 环境 | 命令 |
|---|---|
| Linux x86_64 | `python3 -B -m test.ci --target x86_64-unknown-linux-musl` |
| Linux ARM64 | `python3 -B -m test.ci --target aarch64-unknown-linux-musl` |
| Windows x86_64 | `python -B -m test.ci --target x86_64-pc-windows-msvc` |
| Windows ARM64 | `python -B -m test.ci --target aarch64-pc-windows-msvc` |

这四个任务都验证从临时归档恢复的薄客户端，而不是只执行 `cargo check`。Linux GNU 宿主默认的 `just ci` 只测试本机程序；要检查 musl 归档需显式选择表中目标。不同架构的交叉检查仍用 `just cross-check`。

测试使用独立的临时 Cargo 目录，不依赖 `IJCTL_DAEMON_URL` 或已有的 Daemon JAR，也不会覆盖 `out/` 中的可执行文件或候选包。macOS ARM64 在测试启动器时用不可执行的占位文件满足 `include_bytes!`，用合成 ZIP 测试安装。**测试通过不代表 Kotlin 已编译、账号可登录或 PSI 查询已验收。** 这些步骤分别见下文和[交付说明](delivery.md)。

## 构建独立分析版

在已获授权的 macOS Apple Silicon 机器上准备 Xcode Command Line Tools、`sandbox-exec`、`curl` 和 `tar`。首次从源码编译 Daemon 需要：

| 输入 | 要求 |
|---|---|
| `IJCTL_SERVER_HOME` | 原版 IntelliJ Server `ILS-271.4960.0` 发行根目录，含 `build.txt`、`jbr/`、`lib/`、`plugins/` |
| `IJCTL_JDK_25` | 可选。默认复用引擎的 `jbr/Contents/Home`，也可指定 JDK 25 根目录 |
| `KOTLIN_HOME` | [Kotlin CLI](https://kotlinlang.org/docs/command-line.html) 2.4.10 的发行根目录，含 `build.txt`、`bin/kotlinc` 和 `lib/`。不设置时从 PATH 查找；可使用同版本 IDEA 插件自带的完整 `kotlinc` 目录 |

```sh
export IJCTL_SERVER_HOME="/absolute/path/to/intellij-server-2027.1"
export KOTLIN_HOME="/absolute/path/to/kotlinc"  # PATH 已有匹配版本时可省略
just build             # 本地开发版：out/debug/ijctl
out/debug/ijctl --version
just release           # 测试、校验并生成 out/release/ijctl 和 out/candidate/ 下的单文件包
```

`just package` 是 `just release` 的别名。没有 just 时，`./build --dev`、`./build --jar-only`、`./build`（或 `./build --standalone`）分别对应开发构建、强制编译 Daemon 和发布候选构建。构建不需要业务项目或既有索引，不会创建 Git 标签或发布 Release。

### 修改 Kotlin 与审核

- **常规构建**：`just build` 和 `just release` 优先根据 [tools/daemon.lock](../tools/daemon.lock) 核对源码、引擎、大小和摘要。已有匹配的 `out/daemon/ijctl-daemon.jar` 时无需本机编译器或引擎。要验证新的工具链或引擎安装，请显式运行 `just daemon`。
- **开发构建**：可在未更新发布锁时修改 Kotlin。默认情况下，未审核的 JAR 不会作为已审核输入复用。连续修改 Kotlin 时可选 `just build-cached`（已验证 just 1.60.0），使用[独立的实验性缓存配方](../tools/kotlin.just)校验源码、编译工具、JDK、引擎依赖及输出，需要完整编译环境。该缓存仅用于开发；不支持该语法的旧版 just 请用 `just build`。
- **发布审核**：运行 `just daemon` 强制在禁网沙箱内调用 `kotlinc`。检查 `out/daemon/ijctl-daemon.jar` 的成员、引擎版本和来源，对比 `diff -u tools/daemon.lock out/daemon/ijctl-daemon.lock`。只在审核通过后更新正式锁，不能将候选锁自动提升为发布锁。再执行 `just release` 和真实引擎测试。发布构建不接受未审核源码或不匹配的 JAR。
- **打包**：用[现有打包器](../tools/daemon.py)收集自研 class 和 `META-INF/ijctl-engine`，不直接使用 `kotlinc -d xxx.jar` 的默认归档。JAR 字节未变时保留原文件时间，避免触发 Cargo 的 `include_bytes!` 重新编译。

## 真实引擎测试

需要有效的本机许可、Maven Central 网络访问和没有个人 `~/.m2/settings.xml` 的测试账号。常规和 JVM 测试还需 `MAVEN_HOME` 指向本地 Maven 3 发行根目录。测试项目、状态和 Maven 仓库都在临时目录，卸载测试只操作临时程序副本。

```sh
just integration          # 先执行 just release，再运行常规测试
just integration-online   # 先执行 just release，再运行 --online 测试
just integration-jvm      # Maven、Gradle、JPS 及 Java/Kotlin 跨语言测试
```

- 常规测试：引擎发现、项目识别、并发冷启动、真实 PSI 查询、源码修改与恢复、索引复用和卸载。
- `--online`：另测空缓存下载 Maven 和 JCommander、外部类型、丢失 JAR 重下载、跨项目复用及同时关闭 UDS/TCP 服务。它不是商业引擎下载或真实账号登录测试。
- [JVM 测试](../test/jvm.py)：另需 `IJCTL_JDK_17` 指向 JDK 17，允许下载 Gradle 8.14.3 和 Kotlin 依赖。覆盖 Groovy DSL 多模块 Java、Kotlin DSL 混合项目与纯 Kotlin 重导入、纯 Kotlin 及混合 Maven 项目和 JPS 混合项目。核对双向调用、重载、同行重复、测试根排除、文件同步和索引恢复。日常 CI 不运行这些商业引擎测试。

## 代码结构

1. [Rust 客户端](../cli/src/main.rs) 解析参数；[启动器](../cli/src/standalone.rs) 发现或准备环境、核验许可并生成快照。独立版不运行项目 Wrapper 启动脚本。Gradle 导入会执行项目构建脚本，只可分析可信代码。
2. [生命周期](../cli/src/lifecycle.rs) 串行化冷启动，JVM 继承项目锁直至关闭刷盘。[本地协议](../cli/src/wire.rs) 使用 UDS 或 TCP 回环地址、每次启动生成的令牌和有大小上限的 JSON 帧。
3. [工作区](../daemon/Index.kt) 等待导入成功和索引就绪，按项目启用 Kotlin 支持，核对实际模块、源码根、模块依赖和类根。[快照](../daemon/Snapshot.kt) 记录项目输入和实际绑定的 JAR，正常关闭后写入恢复标记。
4. [签名解析](../daemon/Analysis.kt) 和[调用位置过滤](../daemon/Queries.kt) 在 IntelliJ 分析上下文与读操作中进行，结果只包含普通数据，不把 PSI 对象传给客户端。

交叉检查、CI 和发布前检查见[交付说明](delivery.md)。反馈问题时请只提供最小可公开复现项目；不要附上原始日志、索引、端点文件、Maven 配置或授权信息。
