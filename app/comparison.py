"""发布成效对照的备用导入路径。

规范实现位于 :mod:`app.effectiveness`；本模块原样转出其公开 API，
方便以 ``app.comparison`` 名称接入的调用方。
"""

from app.effectiveness import (  # noqa: F401
    ACTION_LABEL,
    DECIMALS,
    EffectivenessBoard,
    ComparisonBoard,
    ComparisonService,
    EffectivenessService,
    SelectionRateBoard,
    HandoverBoard,
    Comparison,
    ReleaseComparison,
    EffectivenessComparison,
    ComparisonReport,
    build_report,
    build_comparison,
    compare_report,
    compute_report,
    get_report,
    compare_versions,
    comparison_report,
    comparison,
    seed_handover,
    late_old_selection_payload,
    load_scenario,
    record_reply,
    register_query,
    ensure_version,
    resolve_version_token,
    evaluate,
    rate_of,
    format_six,
    quantize_six,
    exact_delta,
    delta_text,
    delta_value,
    delta_sign,
    decision_action,
)
