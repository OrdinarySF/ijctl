# ijctl

[English](README.md) · **简体中文**

在终端里查找 **Java 方法在生产代码中的直接调用**。输入方法签名，得到文件路径和行号。ijctl 使用 IntelliJ Server 的 PSI 和项目索引来区分同名方法和重载，不需要打开 IntelliJ IDEA。

**[v0.0.1](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1)**　独立分析版支持 **macOS Apple Silicon + Maven Java 项目**。其他平台仅有协议客户端，不能独立分析。ijctl 是独立项目，并非 JetBrains 官方产品。

[安装与授权](docs/INSTALL.md) · [构建与测试](docs/DEVELOPMENT.md) · [变更记录](CHANGELOG.md)

## 安装

从 [GitHub Release](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1) 下载经 Developer ID 签名和 Apple 公证的单文件版，按[安装说明](docs/INSTALL.md#macos-arm64单文件分析版)核对摘要、验签并加入 PATH。直接下载不需要 Node.js。

使用原生 ARM64 版 Node.js 的用户也可以通过 npm 安装同一份可执行文件。包名是 [@wahr/ijctl](https://www.npmjs.com/package/@wahr/ijctl)，安装后的命令是 `ijctl`：

```sh
npm install -g @wahr/ijctl@0.0.1
ijctl --version
```

两种方式任选其一。npm 安装的程序请用 `npm uninstall -g @wahr/ijctl` 移除。

## 第一次查询

在一个你信任的 Maven 项目里运行，替换成项目中实际存在的方法：

```sh
ijctl refs 'UserService#getUser(Long)'
```

不必先运行 `ijctl start`。首次查询会检查运行环境、导入项目并建立索引，可能需要几分钟。之后同一项目的查询复用后台进程和持久化索引。

- **需要有效的 IntelliJ Server 授权。** 单文件包含 ijctl 自己的 Daemon，不包含 JetBrains 产品。缺少引擎时，ijctl 会先请求确认，再从官方地址下载。下载或安装即表示接受 [JetBrains 用户协议](https://www.jetbrains.com/legal/docs/toolbox/user/2.0/)。
- **Maven 导入默认联网。** ijctl 可安装缺少的 Maven。Maven 使用自己的设置和本地仓库，可能向仓库发送依赖坐标，扩展也可能执行代码。不要分析不可信项目。
- 使用预编译版不需要安装 just、Rust、Python 或 Kotlin 编译器。详见[安装说明](docs/INSTALL.md)。

## 怎样读查询结果

```sh
ijctl refs 'UserService#getUser'                         # 名称唯一时可省略参数
ijctl refs 'UserService#getUser()'                       # 明确查找无参重载
ijctl --json refs 'com.example.UserService#getUser(java.lang.Long)'
```

若类名或方法名有歧义，ijctl 会列出候选签名，而不会猜测。参数按泛型擦除后的类型匹配。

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
| `ijctl refresh src/main/java/example/User.java` | 通知索引更新一个已知 Java 文件，路径相对项目根目录 |
| `ijctl stop` | 停止当前项目的服务，等待索引刷盘 |
| `ijctl uninstall --dry-run` | 仅限手动安装的单文件版。预览卸载范围。去掉 `--dry-run` 后交互确认，涉及当前 `IJCTL_HOME` 下的**所有项目** |

以上命令支持 `--json`。脚本模式不会询问或打开登录页面；首次授权请先在交互终端完成。退出码：`0` 成功（包括零命中），`1` 分析请求失败，`2` 用法错误，`3` 环境、启动、授权或通信错误。

## 项目和索引

- 从当前目录向上识别 Maven 项目，也可用绝对路径 `IJCTL_PROJECT` 指定根目录。支持直接声明的多模块项目及标准 `src/main/java`、`src/test/java` 源根。
- 每个项目有独立的源码快照、日志和索引，默认在 `~/.ijctl/projects/`。修改已有 Java 文件后再查询即可。新增、删除、重命名文件或更改 POM、SDK、依赖后，请先执行 `ijctl stop` 再查询。
- 默认空闲 15 分钟后自动退出。卸载不会删除原项目、IntelliJ Server、JetBrains 授权或用户 Maven 仓库。
- 本版本不支持 Gradle、Bazel、Kotlin 源码查询、生成代码或自定义源码根。不会运行项目测试，也不提供编译诊断。

## 从源码构建

维护者使用 [just](https://just.systems/) 调度 Cargo 和 `kotlinc`，不依赖 Gradle 缓存。先按[开发说明](docs/DEVELOPMENT.md)准备工具链：

```sh
just check      # 无需商业引擎，检查 Rust 客户端及构建策略
just ci         # 运行本机 CI 测试；macOS ARM64 另测独立版启动器，不启动 JVM
just build      # macOS Apple Silicon 开发版：out/debug/ijctl
just release    # 校验已审核的 Daemon，测试并打包；不会对外发布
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
