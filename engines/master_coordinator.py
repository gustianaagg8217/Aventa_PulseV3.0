from typing import Callable, Dict, List, Optional

from engines.anomaly_detection_engine import (
    AnomalyDetectionEngine,
    AnomalyResult,
)
from engines.adaptive_entry_engine import AdaptiveEntryDecision, AdaptiveEntryEngine
from engines.intelligent_exit_engine import ExitDecision, IntelligentExitEngine
from engines.market_intelligence_engine import MarketIntelligenceEngine, MarketResult
from engines.multi_timeframe_engine import (
    MultiTimeframeEngine,
    MultiTimeframeResult,
)
from engines.news_intelligence_engine import NewsIntelligenceEngine
from engines.performance_analytics_engine import PerformanceAnalyticsEngine
from engines.risk_management_engine import (
    ConsecutiveLossDecision,
    OrderRiskDecision,
    RiskManagementEngine,
    RiskSnapshot,
)
from engines.tick_momentum_engine import MomentumResult, TickMomentumEngine
from engines.exposure_intelligence_engine import ExposureIntelligenceEngine
from engines.execution_intelligence_engine import ExecutionIntelligenceEngine
from engines.central_decision_engine import CentralDecisionEngine
from engines.performance_learning_engine import PerformanceLearningEngine


class MasterEngineCoordinator:
    """Coordinates signal approval and delegates the sole entry dispatch."""

    def __init__(self):
        self.momentum_engine = None
        self.market_engine = MarketIntelligenceEngine()
        self.multi_timeframe_engine = MultiTimeframeEngine()
        self.adaptive_entry_engine = AdaptiveEntryEngine()
        self.intelligent_exit_engine = IntelligentExitEngine()
        self.news_intelligence_engine = NewsIntelligenceEngine()
        self.risk_management_engine = RiskManagementEngine()
        self.performance_analytics_engine = PerformanceAnalyticsEngine()
        self.anomaly_detection_engine = AnomalyDetectionEngine()
        self.exposure_intelligence_engine = ExposureIntelligenceEngine()
        self.execution_intelligence_engine = ExecutionIntelligenceEngine()
        self.central_decision_engine = CentralDecisionEngine()
        self.performance_learning_engine = PerformanceLearningEngine()

    def set_momentum_engine(self, engine: TickMomentumEngine) -> None:
        self.momentum_engine = engine

    def push_tick(self, tick) -> None:
        if self.momentum_engine is None:
            raise RuntimeError("Tick Momentum Engine belum diinisialisasi")
        self.momentum_engine.push(tick)

    def reset_momentum(self) -> None:
        if self.momentum_engine is None:
            raise RuntimeError("Tick Momentum Engine belum diinisialisasi")
        self.momentum_engine.reset()

    def evaluate_anomaly(self, *args, **kwargs) -> AnomalyResult:
        return self.anomaly_detection_engine.evaluate(*args, **kwargs)

    def include_spread_anomaly(self, result: AnomalyResult, spread) -> AnomalyResult:
        return self.anomaly_detection_engine.include_spread(result, spread)

    def evaluate_momentum(self, point: float, min_move_points: float,
                          min_tick_ratio: float) -> MomentumResult:
        if self.momentum_engine is None:
            raise RuntimeError("Tick Momentum Engine belum diinisialisasi")
        return self.momentum_engine.evaluate(
            point, min_move_points, min_tick_ratio
        )

    def analyze_market(self, rates, atr_period: int,
                       momentum_signal: str = "NEUTRAL") -> MarketResult:
        return self.market_engine.analyze(
            rates, atr_period, momentum_signal
        )

    def analyze_multi_timeframe(
        self, rates_by_timeframe, reference_time: float,
        atr_period: int, signal: str,
    ) -> MultiTimeframeResult:
        return self.multi_timeframe_engine.evaluate(
            rates_by_timeframe, reference_time, atr_period, signal
        )

    def analyze_spread(self, *args, **kwargs):
        return self.market_engine.analyze_spread(*args, **kwargs)

    def evaluate_exposure(self, *args, **kwargs):
        return self.exposure_intelligence_engine.evaluate(*args, **kwargs)

    def record_execution(self, *args, **kwargs):
        return self.execution_intelligence_engine.record(*args, **kwargs)

    def execution_summary(self):
        return self.execution_intelligence_engine.summary()

    def evaluate_learning(self, performance_report):
        snapshot = self.performance_learning_engine.evaluate(performance_report)
        self.performance_learning_engine.save_snapshot(snapshot)
        return snapshot

    def central_decide(self, **kwargs):
        return self.central_decision_engine.decide(**kwargs)

    def evaluate_exit(self, *args, **kwargs) -> ExitDecision:
        return self.intelligent_exit_engine.evaluate(*args, **kwargs)

    def evaluate_risk(self, *args, **kwargs) -> RiskSnapshot:
        return self.risk_management_engine.evaluate_portfolio(*args, **kwargs)

    def validate_order_risk(self, *args, **kwargs) -> OrderRiskDecision:
        return self.risk_management_engine.validate_order(*args, **kwargs)

    def evaluate_consecutive_losses(self, *args, **kwargs) -> ConsecutiveLossDecision:
        return self.risk_management_engine.evaluate_consecutive_losses(
            *args, **kwargs
        )

    @property
    def tick_activity(self) -> int:
        if self.momentum_engine is None:
            raise RuntimeError("Tick Momentum Engine belum diinisialisasi")
        return len(self.momentum_engine.mid)

    def plan_entry(self, momentum: MomentumResult, market: MarketResult,
                   blocking_reasons: List[str], minimum_score: float,
                   weights: Dict[str, float],
                   neutral_min_adx: float = 0.0,
                   current_price: Optional[float] = None,
                   max_extension_atr: float = 0.0,
                   minimum_momentum_confidence: float = 0.0,
                   risk_blocking_reasons: Optional[List[str]] = None,
                   multi_timeframe: Optional[MultiTimeframeResult] = None,
                   require_multi_timeframe: bool = False,
                   ) -> AdaptiveEntryDecision:
        return self.adaptive_entry_engine.evaluate(
            momentum, market, blocking_reasons, minimum_score, weights,
            neutral_min_adx, current_price, max_extension_atr,
            minimum_momentum_confidence, risk_blocking_reasons,
            multi_timeframe, require_multi_timeframe,
        )

    def execute_entry(self, decision: AdaptiveEntryDecision,
                      order_executor: Callable[[str], bool]) -> Optional[bool]:
        if (decision.status != "READY"
                or decision.direction not in ("BUY", "SELL")):
            return None
        return order_executor(decision.direction)
