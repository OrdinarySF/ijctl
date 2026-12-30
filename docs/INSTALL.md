# 安装 ijctl

先用 `uname -m` 确认处理器架构。**只有 macOS ARM64 包可独立分析项目**，其余为[薄客户端](#其他平台仅客户端)。GitHub 的平台归档只含一个可执行文件。[项目许可证](../LICENSE)和[第三方声明](../THIRD_PARTY_NOTICES.md)在 GitHub Release 中单独提供，也包含在 npm 包中。请核对来源和校验值；SHA-256 摘要不是发行签名。

**版本范围**：下面的 GitHub 和 npm 安装命令提供 v0.0.1，只支持 Maven 项目中的 Java 调用。Gradle、IntelliJ IDEA（JPS）和 Kotlin 支持尚未发布。要使用这些功能，按[开发说明](DEVELOPMENT.md)执行 `just build`，使用 `out/debug/ijctl` 的绝对路径替代下文的 `ijctl`。切换二进制前先用旧程序执行 `ijctl stop`，避免连到仍在运行的旧服务。

## 从旧版 `ij` 切换

新命令为 `ijctl`，默认状态目录为 `~/.ijctl`，配置变量以 `IJCTL_` 开头。旧版的 `IJ_*` 配置不会自动生效，旧的 `~/.ij` 不会被搬迁或删除。请先在各项目中用原来的 `ij stop` 停止旧服务，再安装新版并按需更新脚本。不要让两版共用同一状态目录。

首次查询会重新建立索引。已安装的兼容 IntelliJ Server 和 Maven 默认仓库可继续使用。如果引擎只装在旧版 `~/.ij/engines/` 下，请将 `IJCTL_SERVER_HOME` 指向该引擎的发行根目录。不要把旧版可执行文件改名当作升级。

## macOS ARM64：通过 npm 安装

需要原生 ARM64 版 Node.js（`node -p 'process.platform + " " + process.arch'` 输出 `darwin arm64`）。请使用完整包名 [@wahr/ijctl](https://www.npmjs.com/package/@wahr/ijctl)，不要省略 `@wahr/`。可选择全局安装，或只用 `npx` 运行：

```sh
npm install -g @wahr/ijctl@0.0.1
ijctl --version

# 不全局安装时
npx @wahr/ijctl@0.0.1 --version
```

npm 包直接提供与 GitHub Release 相同的原生程序，不含安装脚本或 npm 运行时依赖。首次查询仍需[有效的 IntelliJ Server 授权](#首次启动与许可)。如果使用的 registry 尚未提供该版本，或不想安装 Node.js，请按下节手动安装。

**移除 npm 版**：先在各个运行中的项目里执行 `ijctl stop`，再执行 `npm uninstall -g @wahr/ijctl`。这会移除 npm 管理的程序和命令链接，保留 `~/.ijctl`、IntelliJ Server、授权和 Maven 缓存。不要对 npm 命令链接使用 `ijctl uninstall`。

## macOS ARM64：单文件分析版

**签名状态：** Apple 公证只适用于实际提交的可执行文件，不适用于同版本的其他构建。普通本地构建和 CI 产物不会自动获得发行签名或公证。单文件 CLI 首次运行可能需要联网查询公证票据；若系统拦截，请保留安全检查，核对来源和校验值。

从 [v0.0.1 Release](https://github.com/OrdinarySF/ijctl/releases/tag/v0.0.1) 下载 `ijctl-0.0.1-aarch64-apple-darwin.tar.gz` 和 `SHA256SUMS`，放到同一个空目录。确认校验结果为 `OK` 后再解包。解包后请先确认公证检查通过，再继续安装。以下示例仅安装到当前用户目录，不覆盖已有程序。若自己从源码构建，请看[构建说明](DEVELOPMENT.md)。

```sh
shasum -a 256 -c SHA256SUMS
```

确认摘要一致后执行：

```sh
tar -xzf ijctl-0.0.1-aarch64-apple-darwin.tar.gz &&
  codesign --verify --strict --check-notarization -R='notarized' ijctl-0.0.1-aarch64-apple-darwin/ijctl &&
  mkdir -p "$HOME/.local/bin" &&
  test ! -e "$HOME/.local/bin/ijctl" && test ! -L "$HOME/.local/bin/ijctl" &&
  install -m 700 ijctl-0.0.1-aarch64-apple-darwin/ijctl "$HOME/.local/bin/ijctl" &&
  export PATH="$HOME/.local/bin:$PATH" &&
  ijctl --version
```

`export` 只影响当前终端。若需要长期使用，请自行将安装目录加入 PATH。预编译版不需要 just、Rust、Python、Gradle 或 Kotlin 编译器，也不需要手动启动 Daemon。

进入你有权分析的**可信** Maven 项目（源码版也支持 Gradle JVM 和 IntelliJ IDEA 项目），在交互终端中运行：

```sh
cd /path/to/project
ijctl refs 'UserService#getUser(Long)'
ijctl --json status
ijctl stop
```

`start` 可选，可以用它提前准备环境。`refs`、`start` 和 `refresh` 共用启动流程。`status`、`stop`、`--version`、`--help` 不触发安装。

### 首次启动与许可

1. 先找已安装的 **IntelliJ Server ILS-271.4960.0**（不是 IntelliJ IDEA 桌面版）。全新环境下，终端会在一次提示中列出引擎下载、必要时启动 JetBrains 登录及获取 Maven 工具。**下载或安装即表示接受 [JetBrains 用户协议 2.0](https://www.jetbrains.com/legal/docs/toolbox/user/2.0/)**。请先阅读，仅在你有权、同意协议并允许提示中各项操作时输入 `yes`。回车取消。确认仅适用于本次运行，不保存通用授权。
2. CLI 从 [JetBrains 官方地址](https://download.jetbrains.com/language-server/intellij-server/271.4960.0/intellij-server-271.4960.0-aarch64.sit) 获取约 375 MiB 的 ARM64 包。仅允许跳转到 JetBrains 全球或中国 CDN 的同一文件。核对固定长度与内置 SHA-256 后，在临时目录中沙箱解压，检查版本与启动文件，最后原子移入 `~/Applications/intellij-server-2027.1/`。这是 `ijctl` 选用的用户级安装位置，沿用原包目录名，不改发行包，也不往里面放自研 JAR。已有兼容安装直接复用；不迁移旧安装、不覆盖同名目录。
3. 每次启动分析 JVM 前，先运行官方 `license status`。已有有效许可时跳过登录。只有官方明确报告未授权且用户允许时，才启动 JetBrains 的 `license login`。若已有引擎，但尚未确认本次登录，会先询问。登录前检查启动器和 JBR Java 可执行文件的 JetBrains 开发者签名。检查异常不会触发登录。
   - **首次检查**：官方工具可在 `~/Library/Application Support/` 下创建 `JetBrains` 和 `JetBrains/IntelliJServer` 两个目录。该权限仅用于 `license status`，不允许它在这些目录内写入文件，也不授予分析进程。
   - **本机终端**：浏览器打开 JetBrains 登录页，选择具有有效授权的账号。无浏览器时可改用 `IJCTL_LOGIN=code ijctl start`。
   - **SSH**：用带终端的连接（如 `ssh -t 主机名`）。在自己电脑的浏览器中打开官方终端显示的网址，完成登录后，**只在 JetBrains 官方终端提示处粘贴授权码**。不要把验证码、登录链接或密钥发给其他人。
   - 登录超时设为 5 分钟。用户直接与官方程序交互，`ijctl` 不接收或记录授权码，不代为接受协议、启动试用或复制凭据。许可由 JetBrains 管理。登录完成后再次检查许可，只有明确返回 `License: licensed` 才继续。取消、超时或仍无许可时退出，可重新执行原命令；不会重复下载已安装的引擎。
4. 许可通过后，按项目类型准备环境、制作快照、导入或恢复索引、执行原请求。只有 Maven 项目会查找或按需安装 Maven。首次导入可能需要几分钟。其他启动问题请检查错误消息中的日志路径。

**导入默认联网。** Maven 可以访问 Central 及项目声明的仓库，按需解析父 POM、BOM、插件和依赖，也会尝试获取源码及 Javadoc。仓库可能看到依赖坐标，Maven 扩展可能执行代码，请只分析可信项目。程序不运行项目的 `mvnw`。Maven 会读取自己的设置（包括用户 `~/.m2/settings.xml`）；导入过程可以使用其中的镜像和私服配置。请勿分享 Maven 设置、凭据或原始导入日志。

**Gradle（源码版）**：IntelliJ Server 通过 Gradle Tooling API 导入，可能下载并运行 Wrapper 属性指定的发行包，未指定版本时由导入器选择。**构建脚本会执行代码**，请核对下载来源、校验值和构建逻辑。ijctl 不执行项目的 `gradlew` 或 Wrapper JAR。请为项目选择与 Gradle 版本兼容的 JDK，例如通过 `JAVA_HOME` 指定 JDK 17。

### 脚本与自动下载

使用 `--json`、设置了 `CI` 或任一标准流不是终端时，不询问、不打开浏览器、不启动登录。缺失商业引擎且未授权下载、缺少必要工具又禁用自动补齐或没有可用许可时，返回退出码 3。可以先在交互终端执行一次 `ijctl start`。以下两个开关仅控制对应的安装步骤，均不能授权登录：

| 环境变量 | 允许下载 | 禁止下载和提示 |
|---|---|---|
| `IJCTL_FETCH_ENGINE` | 仅已阅读并接受上述条款时，设为完整版本 `ILS-271.4960.0`。不接受通用值 `1` | `0` |
| `IJCTL_FETCH_IMPORTER` | 默认或 `1`，仅在缺少 Maven 时允许自动安装 Maven 3.9.16，不控制仓库访问 | `0` |

`IJCTL_LOGIN=auto|browser|code|off` 选择登录方式。默认自动识别本机或 SSH，`off` 禁用交互登录。两个下载选项均为 `0` 且未指定 `IJCTL_LOGIN` 时也不启动登录。该变量不能跳过许可检查或用户确认。

**禁用安装下载不等于离线模式**。即使两个选项均为 `0`，IntelliJ Server 和构建工具也可联网，包括 `--json` 调用。`IJCTL_FETCH_IMPORTER=0` 不阻止 Gradle 下载发行包、插件或依赖。可手动安装可信的原版引擎并设置 `IJCTL_SERVER_HOME`，指定路径有误时会直接报错，不另行下载。

### 自动发现与覆盖

路径变量使用绝对路径。安装目录、`~/.m2` 与项目应相互独立。

| 变量 | 未设置时 |
|---|---|
| `IJCTL_PROJECT` | 向上查找根目录，遇到 Git 边界停止。Maven 选连续父 POM 的最外层；源码版也查找最近的 Gradle settings 文件，没有时选最近的 build 文件。同目录有多种标记时，按 Maven、Gradle、`.idea/modules.xml` 的顺序选择。可显式选择根目录 |
| `IJCTL_HOME` | `~/.ijctl`，必须为当前用户私有目录（0700），不可放在被分析的项目内 |
| `IJCTL_SERVER_HOME` | 先检查 `~/Library/{Application Support,Caches}/JetBrains/IntelliJServer/` 下与版本匹配的发行目录，再查找 `~/Applications` 和 `/Applications` 下的 `intellij-server-2027.1`、`IntelliJ Server.app/Contents`，PATH 中的 `intellij-server`，最后检查当前状态目录下的 `engines/ILS-271.4960.0` |
| `IJCTL_JDK_25` | IntelliJ Server 的 `jbr/Contents/Home` |
| `IJCTL_JDK_17` | 项目 SDK 优先用 `JAVA_HOME`，其次系统 JDK 17，最后使用引擎的 Java 25。项目需要特定 JDK 时显式配置 |
| `MAVEN_HOME` | 查找已安装的 Maven 3，包括 `M2_HOME`、本地 Wrapper 发行缓存、PATH、IDEA 自带 Maven 及私有运行时 |

### 依赖缓存

- 没有本机 Maven 时，安装器从 Maven Central 下载 Apache Maven 3.9.16 并校验 SHA-256。除此以外，所有 Maven 制品都由 Maven 自行解析，不预下载固定的导入插件依赖清单。
- 使用 [Maven 默认设置](https://maven.apache.org/settings.html)。ijctl 不改变用户主目录，不传入本地仓库参数。修改项目依赖或 Maven 配置前，建议先执行 `ijctl stop`。
- 插件和依赖通常写入 `~/.m2/repository/`。请注意沙箱只允许写入此仓库和项目运行目录；如 Maven 设置将本地仓库改到其他位置，仍可能被系统拒绝。不会静默切换到备用仓库。
- 源码版为每个 Gradle 项目设置独立的 `GRADLE_USER_HOME`（`$IJCTL_HOME/projects/<id>/gradle/`），不连接用户已有的 Gradle Daemon，不把 `~/.gradle` 转为 Maven 仓库。不同项目可能各自下载一份 Gradle 和依赖。编译 ijctl 本身不需要 Gradle。

### 索引与变化

- Maven 单模块及多模块项目：读取根和子模块 POM 的直接 `<modules>`、唯一字面量 `artifactId`。不解析动态 Profile 选模块。v0.0.1 只查询 `src/main/java` 和 `src/test/java` 中的 Java 文件。
- Gradle JVM 项目（源码版）：支持 Groovy DSL 和 Kotlin DSL，入口为 `build.gradle`、`build.gradle.kts`、`settings.gradle` 或 `settings.gradle.kts`。导入器决定子项目和依赖关系。快照包含构建脚本、`gradle/wrapper/gradle-wrapper.properties`、`gradle/libs.versions.toml`、`gradle.lockfile` 和 `gradle/verification-metadata.xml`，不复制 `gradle.properties`、用户设置、资源目录或构建输出。需要额外文件的构建可能无法导入。
- IntelliJ IDEA / JPS（源码版）：通过 `.idea/modules.xml` 定位项目内的 `.iml` 文件，继承项目 SDK 的模块需在 `.idea/misc.xml` 中配置 JDK。支持 `$PROJECT_DIR$/` 下的模块文件和 `file://$MODULE_DIR$/` 下声明的 `src/`、`test/` 源码目录，测试分类由 JPS 模型决定。不复制 `workspace.xml`、数据源、运行配置或独立的 IDE 库配置。未配置的外部库不会自动补齐。
- 对于 Maven 和 Gradle，源码版索引 `src/main/{java,kotlin}` 和 `src/test/{java,kotlin}` 下的 `.java` 和 `.kt` 文件，要求导入后的 IntelliJ 模型识别这些源码根及测试分类。分析结果是生产代码中的直接方法调用，不包含方法引用或全部运行时派发目标。Kotlin 顶层函数按 JVM 文件类查询，如 `ijctl refs 'CallsKt#invokeIt()'`。构建脚本不是查询目标。
- 不支持外部或链接模块、其他自定义源码布局、生成代码、Bazel、Android 或 Kotlin Multiplatform。
- 每个规范项目路径有独立的 `$IJCTL_HOME/projects/<id>/`，包含源码副本、索引和日志，不复制 Maven 仓库。索引记录实际绑定的依赖 JAR；无关项目新增制品不会触发重建。已绑定 JAR 丢失、大小或修改时间变化、上次异常退出时，可能需要重建当前项目的私有索引。不要共享这些目录。编译好的自研 Daemon 按内容摘要释放到 `$IJCTL_HOME/runtime/`。
- 下次 `refs` 会检查已知源码文件的修改时间并同步变化。也可执行 `ijctl refresh 'module/src/main/java/pkg/Example.java'` 主动同步。源码版还支持 `ijctl refresh 'src/main/kotlin/demo/Calls.kt'`，并等待 PSI 反映变更。新增、删除、重命名文件或变更构建配置、依赖、SDK 后，请在项目中 `ijctl stop` 再查询。正常关闭且输入未变时恢复索引。
- `ijctl status` 不唤醒 JVM。`IJCTL_TRANSPORT=uds|tcp` 与 `IJCTL_IDLE_SECONDS=900` 只影响新启动的进程。

### 卸载单文件版

无需进入项目或登录 JetBrains，也不触发安装。请直接运行要移除的那一份 `ijctl`：

```sh
ijctl uninstall --dry-run      # 预览程序路径、状态目录、项目数量及是否含私有 Maven，不停止服务
ijctl uninstall                # 输入 yes 确认，直接回车取消
ijctl --json uninstall --yes   # 非交互卸载，替代上一条命令
```

- 范围是当前 `${IJCTL_HOME:-~/.ijctl}` 下的**所有项目**，不是当前目录的项目。用过自定义 `IJCTL_HOME` 时请设置相同的值。共用该目录的其他 `ijctl` 副本也会失去这些索引，但不会删除其他程序副本。
- 使用正常的认证协议请求停止，等待索引刷盘并释放锁。启动、查询或关闭仍在进行、无法确认目录归属或无法安全停止时会报错；等命令结束后重试，不强杀进程。
- 删除已识别的项目状态目录（含快照、索引、日志及源码版的私有 Gradle 缓存）、自研 Daemon JAR、私有下载的 Maven 及管理锁，再移除当前可执行文件。只删除已清空的父目录。不递归删除整个 `IJCTL_HOME`，不清理其他安装目录、旧版引擎或未识别的缓存。
- 不改原项目、IntelliJ Server、JetBrains 许可、系统 Maven、`~/.m2`、`~/.gradle` 或 shell 配置。通过链接或包管理器安装的副本请用原安装方式移除。
- `--json`、CI 或非交互终端必须显式加 `--yes` 才能实际卸载；`--dry-run` 和 `--yes` 互斥。此命令仅适用于单文件分析版。

## 其他平台：仅客户端

macOS Intel / Linux 支持同机 UDS 或 TCP 回环，Windows 仅 TCP 回环。可直接运行 `ijctl --version`、`ijctl --help`、`ijctl --json status`（Windows 使用 `.\ijctl.exe`）。实际分析需要可执行文件旁的私有 `.work/` 中已配置兼容 v1 端点。返回 `{"running":false}` 只表示未连接。这些包没有本机引擎启动器，不能单独完成分析。卸载时手动删除客户端文件即可，不要删除共享服务的工作目录。
