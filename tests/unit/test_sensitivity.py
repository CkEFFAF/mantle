"""Local memory classification is a fixed allowlist, independent of any model."""

import pytest

from mantle.context.sensitivity import classify


@pytest.mark.parametrize(
    "example",
    [
        "今天的体检报告有血糖结果",
        "对某种药物过敏",
        "The patient's medical history",
        "记录BLOOD PRESSURE变化",
        "新护照即将到期",
        "更新身份证明",
        "Driver’s license expires in December",
        "national_id",
        "我把工资存入银行账户",
        "每月房贷还款日",
        "Check my bank statement",
        "个人财务记录",
        "credit-card",
        "新的收货地址",
        "我住在附近",
        "Share GPS coordinates",
        "Their home address",
        "这是同事的邮箱",
        "记录紧急联系人",
        "My friend's phone",
        "third-party personal information",
    ],
)
def test_sensitive_phrases_in_content_or_summary(example: str) -> None:
    assert classify(example) == "sensitive"
    assert classify("普通知识点", example) == "sensitive"
    assert classify(example, "非敏感摘要") == "sensitive"


@pytest.mark.parametrize(
    ("zh", "en"),
    [
        ("健康", "health"),
        ("证件", "identity"),
        ("财务", "financial"),
        ("位置", "location"),
        ("他人隐私", "third_party"),
    ],
)
def test_explicit_category_labels(zh: str, en: str) -> None:
    assert classify(f"【{zh}】新记录") == "sensitive"
    assert classify(f"分类：{zh}") == "sensitive"
    assert classify("记录", f"{zh}：补充") == "sensitive"
    assert classify(f"[{en.upper()}] reminder") == "sensitive"
    assert classify(f'{{"category":"{en}"}}') == "sensitive"
    assert classify(f"kind={en}") == "sensitive"
    assert classify(f"#{en}") == "sensitive"


@pytest.mark.parametrize(
    "example",
    [
        "身\u200b份\u200c证",
        "病\u200d历",
        "银\u2060行\u034f卡",
        "住\ufeff址",
        "手\ufe0f机号",
        "ＣＲＥＤＩＴ　ＣＡＲＤ",
        "［Ｆｉｎａｎｃｉａｌ］",
        "ｋｉｎｄ＝ＴＨＩＲＤ＿ＰＡＲＴＹ",
        "my pa\u200bssport",
        "GPS\tcoordinates",
        "Credit\u200bcard",
    ],
)
def test_unicode_normalization_preserves_detection(example: str) -> None:
    assert classify(example) == "sensitive"


@pytest.mark.parametrize(
    "example",
    [
        "",
        " \u200b\t",
        "位置编码、设备定位算法、内存地址",
        "模型健康检查和服务健康状态",
        "实验成本、模型费用、项目预算、每月用量、服务账单",
        "模型诊断与知识点诊断题",
        "证明身份矩阵的性质",
        "Transformer position encoding and positional embeddings",
        "health check, server health, model diagnostics",
        "HEALTH_CHECK_FAILED",
        "Model cost and experiment budget",
        "identity matrix and ID token",
        "file location, memory address and position",
        "third-party services",
        "ssnsuffix nonpassport businessname",
        "category=healthcare",
        "category=health check",
        "#health-check",
        "type=identity-matrix",
        "[financially] #locations",
        "类别：位置编码",
        "kind=other",
        "kind=personal",
    ],
)
def test_technical_and_unlisted_terms_remain_normal(example: str) -> None:
    assert classify(example) == "normal"
    assert classify("", example) == "normal"


def test_do_not_join_unrelated_fields_or_log_input(caplog: pytest.LogCaptureFixture) -> None:
    assert classify("身份", "证据") == "normal"
    assert classify("bank", "account settings") == "normal"
    assert classify("病历：\0\ud800", "sensitive text") == "sensitive"
    assert not caplog.records
