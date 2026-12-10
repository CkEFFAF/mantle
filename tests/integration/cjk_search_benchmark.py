"""Compare three PostgreSQL text filters on judged queries and synthetic tenant data."""

import json
import os
from pathlib import Path
from time import perf_counter
from typing import LiteralString
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from psycopg import sql

from mantle.bench.http_reads import p95

ROWS = 100_000
ROUNDS = 6
TENANT = UUID(int=7321)
OTHER = UUID(int=7322)
DOCUMENTS = (
    "生产环境 PostgreSQL 主从切换演练与备份校验均已完成。",
    "调度任务失败后需要人工确认。",
    "PostgreSQL 高可用演练手册记录了主备选举。",
    "光谱校准报告已登记。仪器原始数据可在项目资料内查阅。",
    "光谱设备需要每月校准一次。",
    "光谱校准仪安装指南包含 CUDA 数据处理。",
    "指南介绍 NVIDIA A100 的 CUDA 驱动配置。",
    "NVIDIA H100 的 CUDA 内存使用观察。",
    "GPU2 工作站运行 Mantle 设备客户端。",
    "GPU20 是归档计算节点。",
    "上海市浦东新区实验室网络巡检完成。",
    "上海市黄浦区实验室提交了参会名单。",
    "南京市长江大桥巡查通告已经发布。",
    "市长在南京检查实验室安全。",
    "机器学习模型上线需要人工审批。",
    "学习计划涉及机械制造与排班。",
    "泵站压力异常，运行组已经处理。",
    "压力泵维修进度已同步给值班员。",
    "报告声明磁盘写入完成度为 100%。",
    "报告标记了测试代号 100X。",
    "导入批次 batch_1 已通过校验。",
    "导入批次 batchX1 等待检查。",
    "臺灣資料庫的備份還原演練已完成。",
    "運用手順。日本語の索引を確認します。",
    "维护人员编写备份，恢复演练脚本。",
    "发布前完成备份恢复检查。",
)
QUERIES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("光谱校准", (4, 6)),
    ("光谱 校准", (4, 5, 6)),
    ("主从切换", (1,)),
    ("浦东", (11,)),
    ("浦东新区", (11,)),
    ("长江大桥", (13,)),
    ("市长", (14,)),
    ("机器学习", (15,)),
    ("泵", (17, 18)),
    ("gpu2", (9,)),
    ("CUDA 光谱", (6,)),
    ("100%", (19,)),
    ("batch_1", (21,)),
    ("備份還原", (23,)),
    ("日本語", (24,)),
    ("备份恢复", (25, 26)),
    ("极地返航", ()),
)
BACKGROUND = (
    "数据库主从切换演练通过，检查归档延迟。",
    "市场团队在浦东新区调研机房用电。",
    "光谱校准后导入样品数据并检查阈值。",
    "光谱传感器采集标准数据，需定期校准。",
    "工作站运行芯片模拟与 CUDA 性能测试。",
    "外部应用根据批次编号提交材料。",
    "自动化备份恢复脚本收到确认。",
    "泵站巡检记录和现场工单已同步。",
    "机器学习实验记录了一组阈值与样本。",
    "预算评估与需求文档交由管理团队审阅。",
    "知识库保存资料并记录变更时间。",
    "设计评审将在项目周会中复盘。",
)

_SETUP = """
    CREATE SCHEMA cjk_bench;
    CREATE EXTENSION zhparser WITH SCHEMA cjk_bench;
    CREATE EXTENSION pg_bigm WITH SCHEMA cjk_bench;
    CREATE TEXT SEARCH CONFIGURATION cjk_bench.dictionary (PARSER = cjk_bench.zhparser);
    ALTER TEXT SEARCH CONFIGURATION cjk_bench.dictionary
        ADD MAPPING FOR n,v,a,i,e,l WITH pg_catalog.simple;
    GRANT USAGE ON SCHEMA cjk_bench TO mantle_app;
    CREATE TEMP TABLE cjk_documents (
        owner_id uuid NOT NULL,
        id integer NOT NULL,
        body text NOT NULL,
        characters tsvector GENERATED ALWAYS AS (
            to_tsvector('pg_catalog.simple', public.mantle_search_text(body))) STORED,
        words tsvector GENERATED ALWAYS AS (
            to_tsvector('cjk_bench.dictionary', body)) STORED,
        bigrams text GENERATED ALWAYS AS (lower(body)) STORED,
        PRIMARY KEY (owner_id, id)
    );
    ALTER TABLE pg_temp.cjk_documents ENABLE ROW LEVEL SECURITY;
    ALTER TABLE pg_temp.cjk_documents FORCE ROW LEVEL SECURITY;
    CREATE POLICY tenant ON pg_temp.cjk_documents FOR SELECT TO mantle_app USING (
        owner_id = (SELECT NULLIF(current_setting('mantle.user_id', true), '')::uuid)
    );
    GRANT SELECT ON pg_temp.cjk_documents TO mantle_app;
"""
_BACKGROUND = """
    INSERT INTO pg_temp.cjk_documents (owner_id, id, body)
    SELECT owner, seq, topics[1 + mod(seq, cardinality(topics))]
        || ' 归档批次 ' || seq::text || '，状态待核对。'
    FROM unnest(%s::uuid[]) AS owner
    CROSS JOIN generate_series(%s::integer, %s::integer) AS seq
    CROSS JOIN (SELECT %s::text[] AS topics) AS fixture
"""
_INDEXES: dict[str, LiteralString] = {
    "mantle": "CREATE INDEX cjk_mantle ON pg_temp.cjk_documents USING gin (characters)",
    "zhparser": "CREATE INDEX cjk_zhparser ON pg_temp.cjk_documents USING gin (words)",
    "pg_bigm": (
        "CREATE INDEX cjk_pg_bigm ON pg_temp.cjk_documents USING gin (bigrams cjk_bench.gin_bigm_ops)"
    ),
}
_QUERIES: dict[str, LiteralString] = {
    "mantle": """
        SELECT count(*), array_agg(id ORDER BY id) FILTER (WHERE id <= %s)
        FROM pg_temp.cjk_documents
        WHERE owner_id = %s AND characters @@ public.mantle_search_query(%s)
    """,
    "zhparser": """
        SELECT count(*), array_agg(id ORDER BY id) FILTER (WHERE id <= %s)
        FROM pg_temp.cjk_documents
        WHERE owner_id = %s AND words @@ phraseto_tsquery('cjk_bench.dictionary', %s)
          AND (%s::text IS NULL OR words @@ phraseto_tsquery('cjk_bench.dictionary', %s))
    """,
    "pg_bigm": """
        SELECT count(*), array_agg(id ORDER BY id) FILTER (WHERE id <= %s)
        FROM pg_temp.cjk_documents
        WHERE owner_id = %s AND bigrams LIKE cjk_bench.likequery(lower(%s))
          AND (%s::text IS NULL OR bigrams LIKE cjk_bench.likequery(lower(%s)))
    """,
}


def _prepare(connection: psycopg.Connection) -> dict[str, dict[str, float | int]]:
    connection.execute("SET temp_buffers = '128MB'")
    connection.execute(_SETUP)
    for owner in (TENANT, OTHER):
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO pg_temp.cjk_documents (owner_id, id, body) VALUES (%s, %s, %s)",
                [(owner, index, doc) for index, doc in enumerate(DOCUMENTS, start=1)],
            )
    connection.execute(_BACKGROUND, ([TENANT, OTHER], len(DOCUMENTS) + 1, ROWS, list(BACKGROUND)))
    indexes = {}
    for method, statement in _INDEXES.items():
        start = perf_counter()
        connection.execute(statement)
        elapsed = (perf_counter() - start) * 1000
        size = connection.execute(
            "SELECT pg_relation_size(%s::regclass)", (f"pg_temp.cjk_{method}",)
        ).fetchone()
        assert size is not None and size[0] > 0
        indexes[method] = {"size_bytes": size[0], "build_ms": round(elapsed, 2)}
    connection.execute("ANALYZE pg_temp.cjk_documents")
    return indexes


def _params(method: str, query: str) -> tuple[object, ...]:
    if method in ("zhparser", "pg_bigm"):
        first, _, second = query.partition(" ")
        return len(DOCUMENTS), TENANT, first, second or None, second or None
    return len(DOCUMENTS), TENANT, query


def _match(connection: psycopg.Connection, method: str, query: str) -> tuple[int, list[int]]:
    row = connection.execute(_QUERIES[method], _params(method, query), prepare=False).fetchone()
    assert row is not None
    return row[0], row[1] or []


def _plan_indexes(plan: dict[str, object]) -> list[str]:
    name = plan.get("Index Name")
    indexes = [name] if isinstance(name, str) else []
    children = plan.get("Plans")
    if isinstance(children, list):
        for child in children:
            indexes.extend(_plan_indexes(child))
    return indexes


def _measure(connection: psycopg.Connection) -> dict[str, dict[str, object]]:
    report: dict[str, dict[str, object]] = {}
    for method in _QUERIES:
        timings = []
        counts = [_match(connection, method, query) for query, _ in QUERIES]
        for _ in range(ROUNDS):
            for query, _ in QUERIES:
                start = perf_counter()
                _match(connection, method, query)
                timings.append((perf_counter() - start) * 1000)
        cases = [
            {"query": query, "expected": list(expected), "found": hits, "matches": total}
            for (query, expected), (total, hits) in zip(QUERIES, counts, strict=True)
        ]
        correct = sum(case["expected"] == case["found"] for case in cases)
        relevant = sum(
            len(set(expected) & set(hits))
            for (_, expected), (_, hits) in zip(QUERIES, counts, strict=True)
        )
        returned = sum(len(hits) for _, hits in counts)
        assert relevant > 0, f"{method} did not match any judged documents"
        query = "长江大桥"
        plan = connection.execute(
            sql.SQL("EXPLAIN (FORMAT JSON) ") + sql.SQL(_QUERIES[method]),
            _params(method, query),
            prepare=False,
        ).fetchone()
        assert plan is not None
        report[method] = {
            "p95_ms": round(p95(timings), 3),
            "exact_queries": correct,
            "precision": round(relevant / returned, 4),
            "recall": round(relevant / sum(len(expected) for _, expected in QUERIES), 4),
            "example_plan": {"query": query, "indexes": _plan_indexes(plan[0][0]["Plan"])},
            "queries": cases,
        }
    return report


@pytest.mark.integration
def test_cjk_search_benchmark(migrated_database: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(migrated_database.admin)) as connection:
        version = connection.info.server_version
        size = _prepare(connection)
        extensions = dict(
            connection.execute(
                "SELECT extname, extversion FROM pg_extension WHERE extname IN ('pg_bigm', 'zhparser')"
            ).fetchall()
        )
        unrestricted = _measure(connection)
        connection.execute("SET LOCAL ROLE mantle_app")
        connection.execute("SELECT set_config('mantle.user_id', %s, true)", (str(TENANT),))
        assert connection.execute("SELECT count(*) FROM pg_temp.cjk_documents").fetchone() == (
            ROWS,
        )
        assert connection.execute(
            "SELECT count(*) FROM pg_temp.cjk_documents WHERE owner_id = %s", (OTHER,)
        ).fetchone() == (0,)
        tenant = _measure(connection)
        for method in _QUERIES:
            assert tenant[method]["queries"] == unrestricted[method]["queries"]
        connection.rollback()

    report = {
        "postgres_version": version,
        "extensions": extensions,
        "rows_per_tenant": ROWS,
        "tenants": 2,
        "judged_documents": len(DOCUMENTS),
        "queries": len(QUERIES),
        "measured_rounds": ROUNDS,
        "indexes": size,
        "without_rls": unrestricted,
        "with_rls": tenant,
    }
    evidence = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    target = os.environ.get("MANTLE_TEST_CJK_REPORT")
    if target:
        Path(target).write_text(evidence, encoding="utf-8")
    print(evidence, end="")
