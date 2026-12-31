# ijctl 候选包交付

## 发布前检查

**候选构建不等于已发布。** 对外说明应将 macOS Apple Silicon 独立版与五个仅能连接现有服务的客户端分开。程序名与版本由 [Cargo.toml](../cli/Cargo.toml) 提供；`--version`、帮助、归档命名和标签校验须一致。

- [ ] 核对 ijctl 的 [Apache License 2.0](../LICENSE) 与 [Cargo.toml](../cli/Cargo.toml) 的 `Apache-2.0` 声明一致。分发二进制时随附 `LICENSE` 和[第三方声明](../THIRD_PARTY_NOTICES.md)，包括单独分发某个平台的包时。
- [ ] 复核 [JetBrains 用户协议](https://www.jetbrains.com/legal/docs/toolbox/user/2.0/)（尤其 §3.5、§3.6）、适用订阅条款及 Server 内部 API 的使用与分发边界。不要上传引擎、授权文件或个人环境。必要时先取得书面许可。
- [ ] 对照待发布源码清单，确认不含本地归档、构建产物、下载缓存、测试项目、凭据或机器路径。在干净目录按[构建说明](DEVELOPMENT.md)重建并检查包内文件。
- [ ] 由有权用户在没有 `~/Library/Application Support/JetBrains` 的全新 macOS 账号中验收官方引擎下载、协议和授权流程、首次查询、正常停止及卸载。不要预建目录或先手动运行 `license status`，否则可能掩盖首次初始化失败。
- [ ] 确认可信 Daemon 制品来源及目标提交。经授权运行 CI，复核实际支持的平台、校验清单、第三方声明和发布说明。只发布已单独验收的目标。
- [ ] 用 Developer ID Application 签名 macOS CLI（标识符 `ijctl.cli`），启用 Hardened Runtime 和安全时间戳。将签名后的 `ijctl` 放进 ZIP 提交给 Apple，确认 `notarytool` 最终状态为 `Accepted`。交付的 tar.gz 必须包含同一份二进制，核对校验清单并从交付包解压复验：`codesign --verify --strict --check-notarization -R='notarized' ./ijctl`。裸 Mach-O 不能直接装订票据；不要以 `spctl --assess --type execute` 对应用包的判断代替 CLI 公证检查。
- [ ] 在干净机器上从实际下载入口验收首次运行。SSH 复制的文件可能不含浏览器下载隔离标记，公证检查通过也不能代替这一步。
- [ ] 发布前更新 [CHANGELOG](../CHANGELOG.md) 的状态和日期。经审核由维护者推送正式标签，再由[正式发布工作流](RELEASE.md)签名、公证、上传和发布。手动交付不会自动发布。

## 交付边界

[测试](../.github/workflows/test.yml)和[交付](../.github/workflows/cli.yml)工作流都只请求 `contents: read`，不保留 checkout 凭据，不使用私有 runner，不运行或上传商业引擎、授权、业务项目或索引。每个平台归档中只允许 **一个** 可执行文件。macOS ARM64 在 Rust 编译时嵌入已核验的自研 Daemon；其他平台仍是客户端，见[安装说明](INSTALL.md)。

用户首次运行时按需下载的商业引擎不属于 CI 的构建输入。macOS ARM64 安装测试仅用本地合成的 ZIP 夹具验证摘要拒绝、解压、并发安装与复用，不下载引擎或接受协议。升级引擎时还需核对 [Rust 安装器](../cli/src/standalone/engine.rs) 的官方地址、允许的 CDN、协议版本、归档长度和固定 SHA-256，并在已获授权的机器上重新验收。

## 自研 Daemon 的发布输入

Kotlin 代码使用固定版 IntelliJ Server 内部 API，不能只用通用 JVM SDK 编译。构建机器和最终用户的依赖不同。

1. 维护者在获准的 macOS ARM64 机器上按[构建说明](DEVELOPMENT.md)设置 `IJCTL_SERVER_HOME` 并准备 `kotlinc` 2.4.10，执行 `just daemon`（兼容 `./build --jar-only`）。将生成 `out/daemon/ijctl-daemon.jar` 和 `out/daemon/ijctl-daemon.lock`。只打包新编译的自研顶层 class 和引擎版本，不打包引擎库、授权、业务源码、机器路径或 Kotlin 运行库。
2. 修改 Kotlin 源码后需重新构建、检查归档和许可、更新 [tools/daemon.lock](../tools/daemon.lock) 并完成实际引擎验证。锁记录源码摘要、引擎版本、JAR 字节数和 SHA-256。不要把 JAR 提交进 Git。仅改 Rust 时可复用同一 JAR。
3. 交付前由获授权的维护者将核验过的 **自研 JAR** 放到团队可控的制品服务，设置仓库变量 `IJCTL_DAEMON_URL` 为直接 HTTPS 地址。不在 URL 中携带凭据，不接受重定向。本地已有 JAR 不代表 GitHub 已配置该输入。
4. 手动打包的 macOS ARM64 job 通过 [tools/daemon.py](../tools/daemon.py) 下载并核对锁，编译 `--features standalone`，以 `include_bytes!` 嵌入精确字节。缺地址、错版本、源码与锁不一致、摘要不符均失败，不能静默退回薄客户端。汇总任务从最终二进制再次核对内嵌内容。用户无需接触此 URL 或单独安装 JAR。

## 测试 CI：ijctl tests

PR、推送至 `main` 或手动选择 **ijctl tests** 时运行。不要求配置 `IJCTL_DAEMON_URL`，不上传制品，也不写入发布目录。

1. Ubuntu 运行 Rust 格式检查和 Python 构建、打包策略测试，包括核对 Kotlin 源码与 `tools/daemon.lock`。这一步不编译或执行 Kotlin。
2. Linux musl 和 Windows MSVC 各测 x86_64、ARM64，加上 macOS ARM64，共五个原生任务。每个任务都安装对应架构的 Rust 工具链，运行严格 Clippy、单元测试和客户端协议测试。Linux 使用同架构的 GNU 宿主工具链链接 musl；Windows 使用对应的 MSVC 工具链，仅走 TCP。
3. Linux、Windows 的[测试入口](../test/ci.py)复用[交付打包器](../tools/delivery.py)，在临时目录生成 tar.gz 或 ZIP，检查文件格式、架构、成员和路径。从包中恢复程序，在含空格的安装路径下执行，检查版本、帮助、空状态、停止以及无本地服务时的错误。临时包随任务清理。
4. macOS ARM64 另用临时占位文件编译并测试独立版启动器，覆盖安装、授权提示、项目选择、缺引擎时的错误和卸载保护。占位版本不打包。真实授权、Maven / Gradle / JPS 导入和 Java / Kotlin PSI 结果仍需在授权机器上验收，见[真实引擎测试](DEVELOPMENT.md#真实引擎测试)。

## 手动交付：ijctl candidate delivery

1. 可手动触发，也可由正式发布工作流通过 `workflow_call` 调用。仅后者允许[复用已发布的锁定 Daemon](RELEASE.md#4-确认可用的-daemon)。先检查来源为 `main` 或与 `cli/Cargo.toml` 一致的 `vX.Y.Z` 标签，再调用同一提交的 **ijctl tests**。所有测试通过后才能打包。Rust 版本由测试工作流的 `RUSTUP_TOOLCHAIN` 固定并传给打包任务。两条工作流均先获取 `cli/Cargo.lock` 锁定的 crate，再离线执行 Cargo 检查、测试或构建，无需在 runner 安装 just、kotlinc 或商业引擎。
2. 六个平台分别调用与本地 `just release` 共用的 `tools.delivery native`，重新测试并链接交付版本。macOS ARM64 必须用已核验的自研 JAR，不能复用占位文件。检查文件格式、CPU、归档成员、权限与本机路径；从包中恢复程序并在隔离目录执行冒烟测试。中间 `candidate-<target>` 保留 1 天。
3. 六个目标全部通过后，汇总任务重新验证归档，拒绝额外或缺失的包、重复成员和链接。生成归档校验清单 `SHA256SUMS` 及记录版本和提交号的 `REVISION`，同时附上 `LICENSE` 和 `THIRD_PARTY_NOTICES.md`。最终 `ijctl-delivery-<完整提交号>` 保留 14 天。不自动打标签、创建 Release、签名或公证。SHA-256 不是发行签名。

| Runner | 目标 | 格式 |
|---|---|---|
| `macos-15` | `aarch64-apple-darwin` | tar.gz，嵌入自研 Daemon |
| `macos-15-intel` | `x86_64-apple-darwin` | tar.gz |
| `ubuntu-24.04-arm` | `aarch64-unknown-linux-musl` | tar.gz |
| `ubuntu-24.04` | `x86_64-unknown-linux-musl` | tar.gz |
| `windows-11-arm` | `aarch64-pc-windows-msvc` | zip |
| `windows-2025` | `x86_64-pc-windows-msvc` | zip |

首次启用前需核实 runner 可用性、额度、固定 Actions 版本、许可与发布授权。不得将交叉编译检查、其他架构的二进制或协议夹具视为原生交付验证。

## npm 分发

npm 只分发已签名、公证的 macOS ARM64 独立版。[正式发布](RELEASE.md)使用 npm Trusted Publishing，以下是制品审核要求，不要从仓库根目录或普通构建目录直接发布。

1. 在独立空目录准备 `package.json`、`README.md`、`LICENSE`、`THIRD_PARTY_NOTICES.md` 和 `bin/ijctl`（0755）。使用与已验签的正式归档完全相同的程序，不重编译、不改签。命令名和版本取自 [Cargo.toml](../cli/Cargo.toml)。npm 包名加上 `@wahr/` 作用域，设为 `@wahr/ijctl`；可执行文件仍叫 `ijctl`。
2. 清单限定 `"os": ["darwin"]`、`"cpu": ["arm64"]` 和 `"bin": {"ijctl": "bin/ijctl"}`。使用 `files` 白名单，不添加安装脚本或依赖。
3. 用 `npm pack --ignore-scripts` 生成包，核对五个文件、权限和可执行文件摘要。在临时前缀测试安装、命令链接、签名、公证、`npx` 与 npm 卸载。不要用 `ijctl uninstall` 移除 npm 链接。
4. 只发布验收过的本地 `.tgz`。无发布权限的复验任务从 GitHub 公开地址取回全部附件并校验，对本地文件执行 `npm publish ./<文件名>.tgz --offline --access public --tag latest --ignore-scripts --dry-run`，按同一次运行的 artifact ID 交给 npm 任务。后者再次核对整个制品集和 tgz，使用 [npm 发布入口](../tools/npm.cjs) 将已核验的内存字节直接交给 npm，不按 URL 重新下载。清单中 `_from`、`_resolved` 只记录公开 HTTPS 来源，不含本机路径或临时签名参数，`gitHead` 对应发布提交。发布后从公共 registry 重新安装，复核版本、元数据、完整性和签名。不使用长期 npm 令牌。

## 维护者本地验收

```sh
just ci                              # 本机测试 CI，不是六平台交付验收
just release                         # 核验嵌入，生成 out/release/ijctl 和 out/candidate/ 中的候选包
just integration                     # 授权机器：真实小项目、冷启动、编辑与恢复
just integration-online              # 空缓存、依赖修复、多项目卸载
./cross-check --package              # 只为本机实际链接的目标生成预览包
```

`./cross-check --fetch-std` 可选；仅从已安装 rustup 工具链清单指定的 Rust 官方地址获取缺失标准库，验证 SHA-256 后提取到 `.work/rust-std/<版本>/`。不安装系统目标。交叉检查报告为 `out/cross-check.json`。本机预览包位于 `out/preview/<Rust 版本>/`，校验清单只包含本次成功打包的目标。正式验收以 GitHub 原生矩阵、完整清单和授权机器实测为准。
