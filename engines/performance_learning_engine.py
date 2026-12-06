"""Controlled manual learning recommendations and version metadata."""

from dataclasses import dataclass
from pathlib import Path
import json
import math
import time
from typing import Optional

from engines.app_paths import get_app_data_dir


@dataclass(frozen=True)
class LearningSnapshot:
    version: str
    status: str
    confidence: float
    reason: str
    recommendation: dict


class PerformanceLearningEngine:
    def __init__(self, state_path: Optional[Path] = None):
        self.state_path = Path(
            state_path or
            get_app_data_dir() / "aventa_pulse_learning.json"
        )
        self._versions = {}
        self._active_version = "baseline"
        self._versions["baseline"] = {
            "created_at_msc": int(time.time() * 1000),
            "parameters": {},
            "source": "baseline",
        }

    def evaluate(self, performance_report: dict) -> LearningSnapshot:
        summary = performance_report.get("summary", {}) if isinstance(
            performance_report, dict
        ) else {}
        trade_count = summary.get("trade_count", 0)
        if (isinstance(trade_count, bool)
                or not isinstance(trade_count, int) or trade_count < 0):
            return LearningSnapshot(
                "baseline", "BLOCKED", 0.0,
                "data performance learning tidak valid", {},
            )
        if trade_count < 5:
            return LearningSnapshot(
                self._active_version, "WAITING", 30.0,
                f"sampel rolling hanya {trade_count}; minimum 5 trade",
                {"action": "NONE", "parameters": {}, "reason": "sampel belum cukup"},
            )

        net_profit = summary.get("net_profit", 0.0)
        win_rate = summary.get("win_rate_pct", 0.0)
        if (not isinstance(net_profit, (int, float))
                or not math.isfinite(net_profit)
                or not isinstance(win_rate, (int, float))
                or not math.isfinite(win_rate)):
            return LearningSnapshot(
                self._active_version, "BLOCKED", 0.0,
                "metrik rolling performance tidak valid", {},
            )

        if net_profit > 0 and win_rate >= 55:
            recommendation = {
                "action": "REVIEW",
                "parameters": {},
                "reason": "performa positif konsisten; tinjau manual sebelum perubahan",
            }
            status = "ACTIVE"
            confidence = min(95.0, 50.0 + trade_count)
        elif net_profit < 0:
            recommendation = {
                "action": "REDUCE_RISK",
                "parameters": {},
                "reason": "rolling profit negatif; rekomendasi manual meninjau risiko",
            }
            status = "WARNING"
            confidence = min(95.0, 60.0 + trade_count)
        else:
            recommendation = {
                "action": "HOLD",
                "parameters": {},
                "reason": "belum ada bukti kuat untuk mengubah parameter live",
            }
            status = "WAITING"
            confidence = 50.0
        return LearningSnapshot(
            self._active_version, status, confidence,
            recommendation["reason"], recommendation,
        )

    def save_snapshot(self, snapshot: LearningSnapshot) -> None:
        payload = {
            "active_version": self._active_version,
            "versions": self._versions,
            "latest": {
                "version": snapshot.version,
                "status": snapshot.status,
                "confidence": snapshot.confidence,
                "reason": snapshot.reason,
                "recommendation": snapshot.recommendation,
                "saved_at_msc": int(time.time() * 1000),
            },
        }
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.state_path)

    def register_version(self, version: str, parameters: dict) -> str:
        if not isinstance(version, str) or not version.strip():
            raise ValueError("versi learning tidak valid")
        if not isinstance(parameters, dict):
            raise ValueError("parameter learning tidak valid")
        key = version.strip()
        if key in self._versions:
            raise ValueError("versi learning sudah ada")
        self._versions[key] = {
            "created_at_msc": int(time.time() * 1000),
            "parameters": dict(parameters),
            "source": "manual",
        }
        self._active_version = key
        self.save_snapshot(
            LearningSnapshot(key, "ACTIVE", 100.0, "versi terdaftar", {})
        )
        return key

    def rollback(self, version: str) -> bool:
        if version not in self._versions:
            return False
        self._active_version = version
        self.save_snapshot(
            LearningSnapshot(version, "ACTIVE", 100.0, "rollback terdaftar", {})
        )
        return True
