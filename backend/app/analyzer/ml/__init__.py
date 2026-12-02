"""ML detection (Stage 9, ADR 0009): Isolation Forest on per-node window features + a robust
(Theil-Sen) disk-full forecast. Off by default (ML_ENABLED=false); numpy/scikit-learn are imported
lazily, only when ML is enabled or a CLI command needs them.
"""
