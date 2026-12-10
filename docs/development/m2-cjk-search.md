# M2-07 中文全文检索对比

Mantle 默认继续使用迁移 0023 的逐字短语检索。在这组使用个人租户角色的查询中，现用方案召回全部标注目标，且 p95 最低。两个扩展在基准镜像中保留，方便以后用新的语料复测。

## 测量口径

2026-12-10 在 GitHub Actions 的 Linux 运行器上使用 PostgreSQL 16.16。两个租户各有十万条合成文档，分别包含同一组 26 条人工标注文档。17 个查询覆盖短词、复合词、单字、混合中英文、繁体、日文、字面符号和无结果情形。每种权限模式预热后测量六轮，共 102 次查询。

三个方案在同一张临时表上筛选数据并返回命中总数和标注文档 ID。精确查询数指命中集合与人工标注相同的查询数。精确率和召回率按全部标注文档命中计算。索引空间只计各方案的 GIN 索引。先用数据库管理员查询指定租户，再切换为 `mantle_app` 并设置同一租户。两种模式的命中集合一致，应用角色看不到另一租户的记录。

- Mantle 调用迁移 0023 的 `mantle_search_text` 和 `mantle_search_query`。
- `zhparser` 2.4 使用 SCWS 1.2.3 和上游示例的六种词性映射。查询对各空白分隔词分别做短语匹配，无自定义词典。[zhparser 配置](https://github.com/amutu/zhparser)
- `pg_bigm` 1.2 先将文本转小写，再用 `gin_bigm_ops` 索引和 `likequery` 转义字面模式。[pg_bigm 查询方式](https://github.com/pgbigm/pg_bigm/blob/master/docs/pg_bigm_en.md)

## 实测

| 方案 | 精确查询 | 精确率 | 召回率 | 管理员 p95 | 个人租户 p95 | GIN 空间 | 建索引 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Mantle 逐字短语 | 16/17 | 95.45% | 100% | 40.61 ms | 37.95 ms | 15.95 MiB | 1.44 s |
| `zhparser` | 11/17 | 100% | 71.43% | 24.53 ms | 41.21 ms | 11.43 MiB | 0.78 s |
| `pg_bigm` | 14/17 | 90.91% | 95.24% | 9.44 ms | 46.37 ms | 14.95 MiB | 1.22 s |

“长江大桥”的示例计划中，管理员会话使用了各方案的 GIN 索引，个人租户会话使用顺序扫描。这组结果的延迟口径是查询筛选与计数。带排序、读取和访问元数据更新的记忆检索见 [M2 退出验收](m2-exit.md)。

现用方案把“南京市长江大桥”算入“市长”的结果。`zhparser` 在本次词典配置下排除了这个误匹配，同时漏掉了“浦东”和“備份還原”等目标。`pg_bigm` 的字面子串匹配也命中了 `GPU20`，并漏掉了用逗号隔开的“备份，恢复”。完整 JSON 包含逐条查询、命中数量和示例执行计划。[Linux 基准与产物](https://github.com/CkEFFAF/mantle/actions/runs/48516211354#artifacts)

## 复现

在 Linux 上按[基准说明](../../bench/README.md)构建测试镜像并运行 `cjk_search_benchmark.py`。也可以手动触发 [Mantle nightly verification](https://github.com/CkEFFAF/mantle/actions/workflows/nightly.yml)，下载 `mantle-cjk-evidence`。镜像固定了扩展源码的提交，报告记录数据库与扩展版本。
