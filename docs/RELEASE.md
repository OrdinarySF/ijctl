# 正式发布 ijctl

只有在 `OrdinarySF/ijctl` **新建正式版本标签**才会启动 [release.yml](../.github/workflows/release.yml)。不从 PR、分支、手动交付或某个指定的历史 run 发布。GitHub Release 和 npm 只发布 **macOS Apple Silicon** 独立版；[六目标交付](delivery.md)仍可单独运行，不接触签名和发布权限。

## 首次接入

### 1. 保护发布入口

- 在 [GitHub Environments](https://github.com/OrdinarySF/ijctl/settings/environments) 分别建立 `apple-release` 和 `npm-release`。Deployment branches and tags 选 **Selected branches and tags**，只加 **Tag** `v*.*.*`，不要加同名 Branch。两个环境都只用于正式发布。这个 glob 不是 SemVer 校验。
- **先限定谁能推送发布标签和修改发布代码，再存入密钥或启用 npm 信任。** 建议用 [rulesets](https://github.com/OrdinarySF/ijctl/settings/rules) 限制 `v*.*.*` 的创建、更新和删除，保护 `main` 及工作流变更，并为两个环境配置独立审核。仅靠 YAML 无法阻止已有打标签权限的人在另一个提交上替换整份工作流。开启审核时须核对 SHA 和工作流差异，不要盲目批准。保护策略由仓库管理员决定。
- Actions 默认只读。只允许 GitHub 托管 runner；审核工作流引用的完整 action SHA 和 Node/npm 版本。仓库改名、重建或更换签名证书后要重新核对仓库 ID、信任和指纹。

### 2. Apple 密钥只进入 `apple-release`

从受信任的、由团队管理的签名机准备 **Developer ID Application** 身份。只使用机主批准用于 CI 的、有独立强密码的 PKCS#12 文件，里面只含这一个签名身份及其私钥。可由机主用「钥匙串访问 → 我的证书」选中这一项，单独导出为加密的 .p12；不得导出整个钥匙串或把私钥交给 Agent。密码请使用随机的 32 字节标准 Base64 字符串，CI 只接受无空格的字母、数字及 `_./:+,=@-`，通过管道而非命令行参数交给系统钥匙串工具。不要使用 Apple Development、Installer 或 ad hoc 签名。可用 `security find-identity -v -p codesigning` 查看公开指纹，用 `codesign -dvv 已核验的程序` 查看 TeamIdentifier。

在 [App Store Connect → Users and Access → Integrations](https://appstoreconnect.apple.com/access/integrations/api) 创建同一团队专用的 **Team API Key**，只授予公证所需的最低角色。记录 Key ID 和 Issuer ID，按 Apple 提示一次性下载 `.p8`，由机主安全保管。不要使用个人 API Key、Apple ID 或 App 专用密码。

| 位置 | 名称 | 内容 |
|---|---|---|
| Repository **Variables** | `APPLE_TEAM_ID` | 团队 ID，10 位大写字母或数字 |
| Repository **Variables** | `APPLE_CERTIFICATE_SHA1` | 已批准证书的 40 位大写十六进制指纹，无冒号，作为签名身份选择器 |
| `apple-release` **Secrets** | `APPLE_P12_BASE64`、`APPLE_P12_PASSWORD` | PKCS#12 的单行 Base64 及其密码 |
| `apple-release` **Secrets** | `APPLE_KEY_BASE64`、`APPLE_KEY_ID`、`APPLE_ISSUER_ID` | `.p8` 的单行 Base64、Key ID、Issuer ID |

密钥、密码及其编码值不应写入仓库、命令历史、日志、缓存或附件。可由机主在 GitHub 设置中填写，或在自己的 Mac 上用已登录并有权限的 `gh` 输入。下例假设文件在仓库外，`P12_PATH`、`P8_PATH` 仅为机主本机文件路径；`gh secret set` 无输入管道时会交互式询问值。先用 `gh secret list` 确认没有需要保留的同名密钥。

```sh
set +x
set -o pipefail
repo=OrdinarySF/ijctl
gh variable list -R "$repo"
gh secret list -R "$repo" -e apple-release
# 只在创建或有意轮换时执行；两项变量是可从公开签名查验的元信息。
gh variable set APPLE_TEAM_ID -R "$repo"
gh variable set APPLE_CERTIFICATE_SHA1 -R "$repo"
test -s "$P12_PATH" && base64 < "$P12_PATH" | tr -d '\r\n' | gh secret set APPLE_P12_BASE64 -R "$repo" -e apple-release
gh secret set APPLE_P12_PASSWORD -R "$repo" -e apple-release
test -s "$P8_PATH" && base64 < "$P8_PATH" | tr -d '\r\n' | gh secret set APPLE_KEY_BASE64 -R "$repo" -e apple-release
gh secret set APPLE_KEY_ID -R "$repo" -e apple-release
gh secret set APPLE_ISSUER_ID -R "$repo" -e apple-release
```

公证和签名在两台临时 ARM64 Mac 上执行。只有签名步骤获得 PKCS#12，只有公证步骤获得团队 API Key。临时文件只写到 runner 私有目录，正常退出和失败时均清理。不要开启 shell 跟踪、上传 `RUNNER_TEMP` 或保存公证 ZIP、完整回执和钥匙串。

### 3. npm Trusted Publishing

在 [@wahr/ijctl](https://www.npmjs.com/package/@wahr/ijctl) 的 Settings → Trusted publishing 中新增 **GitHub Actions**：Owner 为 `OrdinarySF`，Repository 为 `ijctl`，Workflow filename 为 `release.yml`（不含目录），Environment 为 `npm-release`，权限仅选直接 **Publish**。不是 Stage publish，不要创建长期令牌，也不要关闭包的 2FA 要求。

也可由有权限的维护者使用 npm 11.21.3 的以下命令。先核对已有配置；完全相同则无需重复创建，存在不同的配置时先请所有者确认，不自动覆盖或撤销。有需要时只在官方页面登录并完成二次验证。

```sh
npm whoami --registry=https://registry.npmjs.org/
npm trust list @wahr/ijctl --registry=https://registry.npmjs.org/
npm trust github @wahr/ijctl --repo=OrdinarySF/ijctl --file=release.yml --env=npm-release --allow-publish --registry=https://registry.npmjs.org/ --dry-run
# 确认配置无误后，去掉 --dry-run 并按 npm 官方提示批准，再用 trust list 复查。
```

`--dry-run` 只校验命令参数，不能证明授权已完成。只有 `npm` job 获得 `id-token: write`，用 GitHub OIDC 换取短期授权并附加 provenance；不读取本机 npm 登录。其他 job 没有这个权限。详见 [npm 官方说明](https://docs.npmjs.com/trusted-publishers/)。

### 4. 确认可用的 Daemon

正式版优先使用仓库变量 `IJCTL_DAEMON_URL`，仅可设为直达已审核自研 JAR 的 HTTPS 地址，不能含认证信息。**仅当此变量为空且锁仍指向 v0.0.2 同一份代码和 JAR 时**，正式交付可从固定的 v0.0.2 GitHub 归档中提取已公开的 JAR 字节：先验证写死的归档 SHA-256，再验证源码、引擎、长度与 [daemon.lock](../tools/daemon.lock)。不执行旧程序、不下载商业引擎、不自动更新锁。换了 Daemon 必须另行提供审核过的新 JAR。单独手动运行 `cli.yml` 仍要求配置该变量。

## 每次发布

1. 在 PR 同步更新 `cli/Cargo.toml`、`cli/Cargo.lock`、[npm 私有模板](../npm/package.json)、两份 README、安装说明及 [CHANGELOG](../CHANGELOG.md) 顶部版本条目。只发布严格递增的 `vMAJOR.MINOR.PATCH`，不含前导零、预发布后缀或构建元数据。已发布的 v0.0.1 和 v0.0.2 不属于自动发布范围。
2. 在已授权环境完成[本地验收](delivery.md#发布前检查)。CI 没有商业引擎或真实许可，不替代真实项目验收。以下演练不会创建标签、签名、公证或发布；最后一步需要本机 ARM64 的 `just release` 候选和 npm，离线打包并删除临时目录。

   ```sh
   python3 -B -m unittest discover -s test
   actionlint .github/workflows/*.yml
   just release
   python3 -B -m tools.release rehearse
   ```

3. 经审核合入主线，等待**目标 SHA 在 main 上的 push 测试**全部通过。核对当前 HEAD、版本、CHANGELOG 与已批准的 SHA，确认两端无冲突。仅由获准维护者在该 SHA 创建对应正式标签并推送这一个标签。**不要用临时标签测试**。CI 本身不建标签或提交，也不会把其他版本一起推送。
4. 查看 `ijctl release`。它在运行仓库脚本前检查主线关系，复核标签解引用、版本、`test.yml` 结果，再复用 `cli.yml → test.yml`。只从本次 run 的指定 artifact ID 取候选，校验 `REVISION`、归档、架构和内嵌 JAR。Apple 阶段验证签名、时间戳、Hardened Runtime、Apple `Accepted`、ZIP 摘要、CDHash 和在线票据。裸 CLI 不支持 stapling。
5. 用同一份签名程序生成 tar.gz 和 npm tgz，只发布这两个归档、`SHA256SUMS`、`LICENSE`、`THIRD_PARTY_NOTICES.md`。先核对草稿及五个 GitHub 摘要，再发布 Latest。无发布权限的复验任务匿名下载、复验签名与票据、比对两个包内的程序，并对本地 tgz 做 npm dry-run。按同一次运行的 artifact ID 交接五个文件、制品集指纹和 tgz 摘要；恢复发布也走这一流程。
6. npm 任务从受控目录复核制品、签名程序字节一致性、清单、README、许可及摘要。[发布入口](../tools/npm.cjs) 只读取本地普通文件，拒绝链接、文件身份变更与摘要不一致；申请 OIDC 授权后再次核对文件身份。发布与 provenance 使用同一个已验证的内存缓冲区，不重新下载或打包。公开 GitHub URL 仅作为来源写入元数据，避免 npm 将本机路径写入 registry。最后从 registry 安装 latest，检查版本、`gitHead`、来源、integrity 和公证，并核对 npm provenance。

发布入口使用固定 Node.js 26.15.1 中 npm 11.21.3 自带的 Trusted Publishing 实现和 `libnpmpublish` 11.2.1。OIDC 模块是 npm 的内部接口，升级前必须重新核对其行为，以及附件、来源字段和 provenance，不能直接改用 `npm publish <URL>` 或将本地文件路径用于正式发布。

## 失败与重跑

- 发布全局串行，不取消正在发布的版本；不要同时推送多个标签。缺测试、缺密钥、版本倒退、身份不符、未知附件、已有版本内容冲突或网络结果不确定都应先排查。不要强推标签、覆盖资产、撤包、降级 `latest` 或绕过审批。
- 优先在原 run **Re-run failed jobs**。已成功的签名 job 产物保留 7 天；公证按签名文件摘要命名 ZIP，查询团队历史并接续同一提交，拒绝失败或歧义记录。`Accepted` 后票据可能迟到，先复验，不要为了刷新票据再次提交。重新签名会改变字节，不能复用原票据。
- GitHub 草稿只补齐缺失文件，已有内容必须完全匹配。部分上传失败时不要从头重签；若草稿冲突或原制品已过期，请维护者核对后再决定如何处置。
- 若 GitHub 已发布，重跑会从同一标签的公开 Release 复验，不重新签名或替换资产。若 npm 已有匹配版本，则跳过发布并只检查下载和安装。npm 命令成功后，版本、latest 和 tgz 可能分别延迟数分钟；最终验证会等待，超时请只重跑验证，不要再次提交。若发布请求结果未知，先在官方 registry 和 `npm stage list @wahr/ijctl` 核实。
