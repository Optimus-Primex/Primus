"""Stellar Horizon check type.

Verifies that a Horizon endpoint is reachable, that ledgers are still closing
within ``max_ledger_lag_seconds``, and computes consensus close-time statistics
(average, min, max close time) across the last ``ledger_window`` ledgers.
"""

from __future__ import annotations

from ...validators import ValidationError
from .. import _http_json
from ..base import DEFAULT_USER_AGENT, CheckResult, CheckType, truncate
from . import common

DEFAULT_LEDGER_WINDOW = 10
MAX_LEDGER_WINDOW = 200
MAX_CLOSE_TIME_THRESHOLD = 3600.0


def _validate_ledger_window(value) -> int:
    if isinstance(value, bool):
        raise ValidationError(f"ledger_window must be an integer between 1 and {MAX_LEDGER_WINDOW}")
    try:
        window = int(value)
    except (TypeError, ValueError):
        raise ValidationError(
            f"ledger_window must be an integer between 1 and {MAX_LEDGER_WINDOW}"
        ) from None
    if not 1 <= window <= MAX_LEDGER_WINDOW:
        raise ValidationError(f"ledger_window must be between 1 and {MAX_LEDGER_WINDOW}")
    return window


def _validate_optional_positive_seconds(value, field: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValidationError(f"{field} must be a positive number")
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{field} must be a positive number") from None
    if parsed <= 0 or parsed > MAX_CLOSE_TIME_THRESHOLD:
        raise ValidationError(f"{field} must be between 0 and {int(MAX_CLOSE_TIME_THRESHOLD)}")
    return round(parsed, 2)


def _compute_close_time_stats(records: list[dict]) -> dict[str, float | int | None]:
    """Compute close-time intervals across descending Horizon ledger records."""

    timestamps = []
    for record in records:
        if not isinstance(record, dict):
            continue
        ts = common.parse_timestamp(record.get("closed_at"))
        if ts is not None:
            timestamps.append(ts)

    intervals: list[float] = []
    for newer, older in zip(timestamps, timestamps[1:], strict=False):
        delta = (newer - older).total_seconds()
        if delta >= 0:
            intervals.append(delta)

    if not intervals:
        return {
            "ledgers_sampled": len(records),
            "intervals_sampled": 0,
            "avg_close_time_seconds": None,
            "min_close_time_seconds": None,
            "max_close_time_seconds": None,
        }

    return {
        "ledgers_sampled": len(records),
        "intervals_sampled": len(intervals),
        "avg_close_time_seconds": round(sum(intervals) / len(intervals), 2),
        "min_close_time_seconds": round(min(intervals), 2),
        "max_close_time_seconds": round(max(intervals), 2),
    }


class StellarHorizonCheck(CheckType):
    slug = "stellar-horizon"
    label = "Stellar Horizon"
    description = "Check a Stellar Horizon endpoint, ledger lag, and close-time health."
    requires_url = True
    default_config = {
        "network": common.DEFAULT_NETWORK,
        "max_ledger_lag_seconds": common.DEFAULT_MAX_LEDGER_LAG,
        "ledger_window": DEFAULT_LEDGER_WINDOW,
        "max_avg_close_time_seconds": None,
        "max_close_time_seconds": None,
    }

    def validate_config(self, config=None, app_config=None) -> dict:
        cleaned = dict(self.default_config)
        cleaned.update(config or {})
        cleaned["network"] = common.normalise_network(cleaned.get("network"))
        cleaned["max_ledger_lag_seconds"] = common.validate_max_lag(
            cleaned.get("max_ledger_lag_seconds")
        )
        cleaned["ledger_window"] = _validate_ledger_window(
            cleaned.get("ledger_window", DEFAULT_LEDGER_WINDOW)
        )
        cleaned["max_avg_close_time_seconds"] = _validate_optional_positive_seconds(
            cleaned.get("max_avg_close_time_seconds"), "max_avg_close_time_seconds"
        )
        cleaned["max_close_time_seconds"] = _validate_optional_positive_seconds(
            cleaned.get("max_close_time_seconds"), "max_close_time_seconds"
        )
        return cleaned

    def run(self, monitor, *, allow_private=False, user_agent=DEFAULT_USER_AGENT):
        config = {**self.default_config, **(monitor.type_config or {})}
        max_lag = common.validate_max_lag(
            config.get("max_ledger_lag_seconds", common.DEFAULT_MAX_LEDGER_LAG)
        )
        ledger_window = _validate_ledger_window(
            config.get("ledger_window", DEFAULT_LEDGER_WINDOW)
        )
        max_avg_close = _validate_optional_positive_seconds(
            config.get("max_avg_close_time_seconds"), "max_avg_close_time_seconds"
        )
        max_single_close = _validate_optional_positive_seconds(
            config.get("max_close_time_seconds"), "max_close_time_seconds"
        )

        base = (monitor.url or "").rstrip("/")
        target = f"{base}/ledgers?order=desc&limit={ledger_window}"

        try:
            code, data, latency = _http_json.request_json(
                target,
                timeout=monitor.timeout_seconds,
                user_agent=user_agent,
                allow_private=allow_private,
            )
        except _http_json.HttpJsonError as exc:
            return CheckResult(False, None, None, truncate(str(exc)))

        if code != 200 or not isinstance(data, dict):
            return CheckResult(False, code, latency, truncate(f"Horizon returned HTTP {code}"))

        records = data.get("_embedded", {}).get("records", [])
        if not records:
            return CheckResult(False, code, latency, "Horizon returned no ledgers")

        latest = records[0] or {}
        sequence = latest.get("sequence")
        lag = common.ledger_lag_seconds(latest.get("closed_at"))
        stats = _compute_close_time_stats(records)
        detail = {
            "network": config.get("network", common.DEFAULT_NETWORK),
            "latest_ledger": sequence,
            "closed_at": latest.get("closed_at"),
            "ledger_lag_seconds": lag,
            "protocol_version": latest.get("protocol_version"),
            **stats,
            "consensus_healthy": False,
        }

        if lag is None:
            return CheckResult(
                False, code, latency, "Latest ledger has no parseable close time", detail
            )
        if lag > max_lag:
            return CheckResult(
                False,
                code,
                latency,
                truncate(f"Ledger lag {lag:.0f}s exceeds {max_lag}s (ledger {sequence})"),
                detail,
            )

        avg_close = stats["avg_close_time_seconds"]
        if max_avg_close is not None and avg_close is not None and avg_close > max_avg_close:
            return CheckResult(
                False,
                code,
                latency,
                truncate(
                    f"Average ledger close time {avg_close:.2f}s exceeds {max_avg_close:.2f}s "
                    f"over {stats['ledgers_sampled']} ledgers"
                ),
                detail,
            )

        observed_max_close = stats["max_close_time_seconds"]
        if (
            max_single_close is not None
            and observed_max_close is not None
            and observed_max_close > max_single_close
        ):
            return CheckResult(
                False,
                code,
                latency,
                truncate(
                    f"Max ledger close time {observed_max_close:.2f}s exceeds "
                    f"{max_single_close:.2f}s over {stats['ledgers_sampled']} ledgers"
                ),
                detail,
            )

        detail["consensus_healthy"] = True
        return CheckResult(True, code, latency, detail=detail)
