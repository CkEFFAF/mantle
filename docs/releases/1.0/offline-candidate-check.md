# Mantle 1.0 离线候选制品检查

在干净的候选提交上运行检查。准备同次构建产出的网关、协议和实验 SDK 三个 wheel，以及完整的 Studio `dist`。使用已经安装锁定依赖的 Python 环境和 Node 22。清单写入工作树外，便于重复检查。

```sh
python scripts/check_release_candidate.py \
  --commit "$(git rev-parse HEAD)" \
  --gateway-wheel /path/to/artifacts/mantle-0.1.0.dev0-py3-none-any.whl \
  --protocol-wheel /path/to/artifacts/mantle_protocol-0.1.3-py3-none-any.whl \
  --sdk-wheel /path/to/artifacts/mantle_sdk-0.3.0-py3-none-any.whl \
  --studio-dist clients/studio/dist > /path/to/evidence/candidate-manifest.json
```

用实际制品替换示例文件名。退出码为 0 时可将 JSON 留作演练证据。失败时终端会给出固定诊断，标准输出为空。

- 核对完整 Git 提交、依赖锁摘要和 Alembic 单一迁移头。网关 wheel 的 `SCHEMA_HEAD` 须匹配迁移头，协议 wheel 的设备协议版本须匹配源码。
- 核对三个 wheel 的发行名、版本、Python 要求与平台标签，以及网关入口和对协议包版本的依赖。从候选提交读取安装包目录的全部源码和数据，并按构建配置核对额外打包的图解验证器资源、渲染库和技能说明。拒绝缺失、过期、重复或多余的文件。构建生成的 wheel 安装元数据单独检查。用校验后的 SDK wheel 在独立 Python 子进程运行 `docs onboarding --help` 与 `reminder set --help`，无需配置设备令牌或服务器。
- 从 Studio 入口追踪启动文件、学习分块、记忆访问、连接器及图解播放器。核对各级引用、缓存标签和 JavaScript 语法。首屏直接使用仓库现有的 `bundle-budget.mjs`，总量须低于 300,000 字节 gzip。清单只包含入口可达的制品文件。

清单包含制品字节数和 SHA-256 摘要、提交、版本和检查指标，省略本机路径、配置和凭据。它标记为 `development-candidate`、`unsigned`。正式签名、SBOM、生产恢复、真实设备以及最终发布签收见 [发布检查清单](checklist.md)。
