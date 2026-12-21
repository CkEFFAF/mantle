"""Local, deterministic defaults for memory sensitivity (m35 §4.4).

A label or a specific phrase in either field is enough. No matched text, category
or score leaves this module. Explicit owner decisions belong to the caller.
"""

import re
import unicodedata
from typing import Literal

# Only match ambiguous terms as labels. "other" and "personal" are not
# automatic escalations. Keep these aliases local to the classifier.
_CATEGORY = (
    r"(?:健康|医疗|证件|财务|位置|他人隐私|他人信息|"
    r"health|medical|identity|financial|finance|location|third[ _-]party)"
)
_LABEL = re.compile(
    rf"[\[【]\s*{_CATEGORY}\s*[\]】]"
    rf"|(?<!\w)#{_CATEGORY}(?![\w-])"
    rf"""|(?<![a-z0-9_])(?:类别|种类|分类|类型|category|kind|type)["']?\s*[:=]\s*["']?{_CATEGORY}"""
    r"""(?=[ \t]*(?:$|["\',;|}\]]))"""
    rf"|^[ \t]*{_CATEGORY}[ \t]*(?:$|[:=])",
    re.MULTILINE,
)

# Avoid matching technical uses such as model diagnostics, health checks,
# position encodings and budgets. Chinese words can adjoin other characters.
_ZH = re.compile(
    r"病历|病史|病情|就诊|确诊|诊断书|诊断报告|体检|住院|用药|服药|处方|过敏|"
    r"血压|血糖|心率|医保|心理健康|健康状况|健康档案|健康记录|健康数据|医疗记录|患有|糖尿病|抑郁症|"
    r"身份证|个人证件|证件信息|证件号|护照|驾照|驾驶证|户口簿|社保卡|社保号|居住证|港澳通行证|"
    r"银行卡|银行账[号户]|银行流水|信用卡|借记卡|工资|薪资|薪水|月薪|年薪|"
    r"个人财务|个人收入|存款|贷款|房贷|欠款|征信|转账|纳税记录|个人资产|"
    r"住址|家庭地址|住宅地址|收货地址|通信地址|居住地|常住地|我住在|我家在|"
    r"我的位置|实时位置|地理位置|定位信息|定位坐标|经纬度|gps\s*坐标|位置轨迹|"
    r"他人隐私|他人信息|第三方隐私|私人电话|私人邮箱|手机号|电话号码|联系方式|"
    r"紧急联系人|微信号|qq号|出生日期|(?:朋友|同事|同学|家人|邻居|他|她)的?(?:电话|邮箱|生日|隐私)"
)
# Latin word boundaries allow adjacent Chinese prose but exclude substrings
# such as "salary" in longer identifiers or "ssn" inside "businessname".
_EN = re.compile(
    r"(?<![a-z0-9])(?:"
    r"medical (?:records?|history|condition|report)|health (?:records?|data)|"
    r"blood ?(?:pressure|sugar)|"
    r"heart rate|prescriptions?|medications?|allerg(?:y|ies|ic)|diagnosed with|mental health|"
    r"passports?|(?:identity|id) ?cards?|identity document|national id|social security number|ssn|"
    r"driver(?:['’]s)? licen[cs]e|driving licen[cs]e|residence permit|"
    r"bank ?(?:accounts?|balance|statements?|cards?)|(?:credit|debit) ?cards?|salary|paycheck|"
    r"mortgage|loan balance|personal (?:income|finances)|tax return|routing number|iban|"
    r"(?:home|residential|mailing|shipping|my) ?address|(?:live|current|my|gps) location|"
    r"gps ?coordinates?|location history|i live (?:at|in)|"
    r"third party (?:privacy|personal information)|contact details|phone ?numbers?|"
    r"private (?:phone|email)|email address|emergency contact|date of birth|"
    r"(?:friend|colleague|coworker|neighbou?r)['’]s (?:phone|email|address|birthday)"
    r")(?![a-z0-9])"
)


def _matches(text: str) -> bool:
    # Strip format controls before composition so a zero-width separator
    # cannot split a keyword or make an explicit tag invisible.
    visible = "".join(
        char
        for char in text
        if unicodedata.category(char) != "Cf"
        and char != "\u034f"
        and not "\ufe00" <= char <= "\ufe0f"
        and not "\U000e0100" <= char <= "\U000e01ef"
    )
    normalized = unicodedata.normalize("NFKC", visible).casefold()
    if _LABEL.search(normalized) or _ZH.search(normalized):
        return True
    return _EN.search(re.sub(r"[\s_-]+", " ", normalized)) is not None


def classify(content: str, summary: str | None = None) -> Literal["normal", "sensitive"]:
    if _matches(content) or (summary and _matches(summary)):
        return "sensitive"
    return "normal"
