# 变更记录

## [0.0.1](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1) — 2026-12-30

首个公开版本，面向在 macOS Apple Silicon 上使用 Maven 的 Java 开发者。

项目名和命令统一为 `ijctl`，配置变量使用 `IJCTL_*`，默认状态目录为 `~/.ijctl`。试用过旧版的用户请参阅[迁移说明](docs/INSTALL.md#从旧版-ij-切换)。

### 包含的功能

- 通过 `ijctl refs` 按方法签名查询生产代码中的直接调用，支持跨模块、重载区分、文件路径和行号。支持 JSON 输出。
- 首次使用时查找兼容的 IntelliJ Server，按需引导用户确认下载和官方登录；自动查找项目 JDK 和 Maven。
- 按项目复用后台进程和磁盘索引。已有源码修改可在查询时同步，也可用 `ijctl refresh` 主动通知。
- 提供 `start`、`status`、`stop` 和带预览的 `uninstall`。卸载保留原项目、外部工具和用户仓库。

### 使用边界

- 本次仅发布 macOS ARM64 独立分析版。GitHub 归档和 npm 包 `@wahr/ijctl` 使用同一份经 Developer ID 签名、Apple 公证的可执行文件。其他平台仅有薄客户端源码，需要同机兼容服务。
- 需要授权的 IntelliJ Server `ILS-271.4960.0`，安装包不包含该产品。Maven 导入默认联网。
- 支持直接声明的 Maven 模块和标准 Java 源根。项目结构、依赖或 SDK 改变后需要重启项目服务。

ijctl 自有代码采用 [Apache License 2.0](LICENSE)。另见[安装与卸载](docs/INSTALL.md)及[第三方声明](THIRD_PARTY_NOTICES.md)。
