# ijctl

[English](README.md) · **简体中文**

在终端里查找 **Java 和 Kotlin 方法在生产代码中的直接调用**。输入方法签名，得到文件路径和行号。IntelliJ Server 负责解析重载、跨模块和跨语言调用，不用打开 IntelliJ IDEA。

**源码版**支持在 **macOS（Apple 芯片）** 上分析 Maven、Gradle JVM 和 IntelliJ IDEA（JPS）项目。GitHub 和 npm 上的 [v0.0.1 发行版](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1) 仍只支持 Maven 和 Java。使用 Gradle、JPS 或 Kotlin 时，请先[从源码构建](#从源码构建)，改用 `out/debug/ijctl`。其他平台仅有协议客户端。ijctl 是独立项目，并非 JetBrains 官方产品。

[安装与授权](docs/INSTALL.md) · [构建与测试](docs/DEVELOPMENT.md) · [变更记录](CHANGELOG.md)

## 安装

从 [GitHub Release](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1) 下载经 Developer ID 签名和 Apple 公证的 **v0.0.1** 单文件版，按[安装说明](docs/INSTALL.md#macos-arm64单文件分析版)核对摘要、验签并加入 PATH。直接下载不需要 Node.js。

使用原生 ARM64 版 Node.js 的用户也可以通过 npm 安装同一份可执行文件。包名是 [@wahr/ijctl](https://www.npmjs.com/package/@wahr/ijctl)，安装后的命令是 `ijctl`：

```sh
npm install -g @wahr/ijctl@0.0.1
ijctl --version
```

两种方式任选其一。npm 安装的程序请用 `npm uninstall -g @wahr/ijctl` 移除。

## 第一次查询

在你信任的项目里运行，替换成项目中实际存在的方法：

```sh
ijctl refs 'UserService#getUser(Long)'
```

不必先运行 `ijctl start`。首次查询会检查运行环境、导入项目并建立索引，可能需要几分钟。之后同一项目的查询复用后台进程和持久化索引。

- **需要有效的 IntelliJ Server 授权。** 单文件包含 ijctl 自己的 Daemon，不包含 JetBrains 产品。缺少引擎时，ijctl 会先请求确认，再从官方地址下载。下载或安装即表示接受 [JetBrains 用户协议](https://www.jetbrains.com/legal/docs/toolbox/user/2.0/)。
- **只导入可信项目。** 即使使用 `--json`，导入也可能执行 Maven 扩展或 Gradle 构建脚本，并向远程仓库发送依赖坐标。Maven 使用自己的设置和仓库。Gradle 使用项目独立的私有缓存，可能下载发行包。
- 使用预编译版不需要安装 just、Rust、Python 或 Kotlin 编译器。详见[安装说明](docs/INSTALL.md)。

## 怎样读查询结果

```sh
ijctl refs 'UserService#getUser'                         # 名称唯一时可省略参数
ijctl refs 'UserService#getUser()'                       # 明确查找无参重载
ijctl --json refs 'com.example.UserService#getUser(java.lang.Long)'
```

若类名或方法名有歧义，ijctl 会列出候选签名，而不会猜测。参数按泛型擦除后的 JVM 类型匹配。

例如，`demo.Target` 声明了 `fun ping(i: Int)`，源码版可以用 `Target#ping(Int)` 或 `Target#ping(int)` 查询，返回的签名是 `demo.Target#ping(int)`。查询 `Calls.kt` 中的顶层函数时使用 JVM 类名，例如 `CallsKt#invokeIt()`。结果同时包含 Java 和 Kotlin 调用位置。

| JSON 字段 | 含义 |
|---|---|
| `symbol` | 实际解析到的完整方法签名 |
| `raw` | IntelliJ 在项目中找到的原始引用数，可能包含测试或非调用引用 |
| `locations` | 生产代码中解析到目标方法的直接调用，格式为 `相对路径:行号`，行号从 1 开始。同一行调用两次会列出两次 |

这是静态调用位置，不是实现类列表，也不是运行时调用链。

## 命令

| 命令 | 作用 |
|---|---|
| `ijctl refs 'Class#method(Type)'` | 查询项目内声明的方法，按需启动服务 |
| `ijctl start` | 提前导入项目或恢复索引 |
| `ijctl status` | 查看当前项目的进程和索引概况，不启动服务 |
| `ijctl refresh src/main/java/example/User.java` | 按项目相对路径同步已知源码文件，源码版也接受 `.kt` 文件 |
| `ijctl stop` | 停止当前项目的服务，等待索引刷盘 |
| `ijctl uninstall --dry-run` | 仅限手动安装的单文件版。预览卸载范围。去掉 `--dry-run` 后交互确认，涉及当前 `IJCTL_HOME` 下的**所有项目** |

以上命令支持 `--json`。脚本模式不会询问或打开登录页面；首次授权请先在交互终端完成。退出码：`0` 成功（包括零命中），`1` 分析请求失败，`2` 用法错误，`3` 环境、启动、授权或通信错误。

## 项目和索引

ijctl 从当前目录向上查找项目根目录，遇到 Git 边界停止。也可用 `IJCTL_PROJECT` 指定根目录的绝对路径。

- **Maven**：需要 `pom.xml`，多模块项目须显式声明子模块。v0.0.1 只索引 Java 文件，在混合项目中会遗漏 Kotlin 调用。
- **Gradle（源码版）**：识别 `settings.gradle[.kts]` 或 `build.gradle[.kts]`。IntelliJ Server 负责导入构建配置和子项目。快照包含构建脚本、Wrapper 属性和标准版本目录，不复制 `gradlew`、Wrapper JAR 或 `gradle.properties`。依赖未复制文件的项目可能无法导入。
- **IntelliJ IDEA / JPS（源码版）**：没有 Maven 或 Gradle 构建文件时，读取 `.idea/modules.xml`、`.idea/misc.xml` 中的项目 SDK 和声明的 `.iml` 文件。源码目录需位于项目内的 `src/` 或 `test/` 下，测试分类由模块模型决定。
- **Maven 和 Gradle 源码根**：源码版索引 `src/main/{java,kotlin}` 和 `src/test/{java,kotlin}` 下的 `.java`、`.kt` 文件。
- **查询范围**：`locations` 排除测试调用和 `target::ping` 这类方法引用。当前范围不包括 Bazel、Android、Kotlin Multiplatform、生成代码和其他源码布局。
- **更新**：每个项目有独立的快照、日志和索引，默认位于 `~/.ijctl/projects/`。编辑已有文件后再次查询即可。新增、删除、重命名文件或更改构建配置、SDK、依赖后，请先执行 `ijctl stop` 再查询。
- **生命周期**：默认空闲 15 分钟后自动退出。卸载保留原项目、IntelliJ Server、JetBrains 授权和用户仓库。

## 从源码构建

维护者使用 [just](https://just.systems/) 调度 Cargo 和 `kotlinc`，不依赖 Gradle 缓存。先按[开发说明](docs/DEVELOPMENT.md)准备工具链：

```sh
just check      # 无需商业引擎，检查 Rust 客户端及构建策略
just ci         # 运行本机 CI 测试；macOS ARM64 另测独立版启动器，不启动 JVM
just build      # macOS Apple Silicon 开发版：out/debug/ijctl
just release    # 校验并测试 out/release/ijctl，打包到 out/candidate/，不会对外发布
```

## 仓库导航

| 路径 | 内容 |
|---|---|
| [cli/](cli/) | Rust 命令行、安装、授权引导、进程管理和本地通信 |
| [daemon/](daemon/) | Kotlin 项目快照、IntelliJ 工作区、索引、PSI 查询 |
| [test/](test/) · [cli/tests/](cli/tests/) | 真实引擎集成测试、打包策略及客户端协议测试 |
| [justfile](justfile) · [build](build) · [tools/](tools/) · [cross-check](cross-check) | 维护者构建、交叉检查和打包工具 |
| [docs/](docs/) | 安装、构建、[候选包交付](docs/delivery.md)与限制 |

## 许可证

ijctl 自有代码（包括 Rust CLI 和 Kotlin Daemon）采用 [Apache License 2.0](LICENSE)（`Apache-2.0`）。

第三方依赖适用各自的许可证，详见[第三方声明](THIRD_PARTY_NOTICES.md)。IntelliJ Server 和 JetBrains Runtime 不随 ijctl 分发，使用它们仍须遵守 [JetBrains 用户协议](https://www.jetbrains.com/legal/docs/toolbox/user/2.0/)及适用的订阅条款。
