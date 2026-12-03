"""
PersonalizationEngine — multi-objective route scoring for PuneSync.

Scores candidate routes based on user profile weights (speed / cost / comfort)
and learns from completed trips to personalize future recommendations.
"""

import math
from typing import Any, Dict, List, Optional

from shared.schemas import UserProfile, ObjectiveWeights


class PersonalizationEngine:
    """Multi-objective route scoring and profile auto-learning."""

    def __init__(self) -> None:
        self._comfort_mode_map = {
            "walk": 0.9,
            "metro": 0.85,
            "pmpml_feeder": 0.6,
            "auto_pod": 0.8,
            "shared_auto_pod": 0.7,
        }

    # ------------------------------------------------------------------ #
    # Route scoring
    # ------------------------------------------------------------------ #
    def score_candidate_route(
        self,
        route_metrics: Dict[str, Any],
        user_profile: Optional[UserProfile] = None,
    ) -> Dict[str, float]:
        """
        Score a candidate route on a 0–1 scale across three objectives.

        Args:
            route_metrics: Dict with keys:
                - total_time_mins: float
                - total_cost_inr: float
                - walk_mins: float
                - num_interchanges: int
                - legs: list of ItineraryLeg dicts (for comfort)
            user_profile: Optional UserProfile for weighting.

        Returns:
            {
                "speed_score": float,   # 1 = fastest
                "cost_score": float,    # 1 = cheapest
                "comfort_score": float, # 1 = most comfortable
                "weighted_score": float,# weighted sum per user_profile
            }
        """
        weights = user_profile.objective_weights if user_profile else None
        speed_w = weights.speed if weights else 0.5
        cost_w = weights.cost if weights else 0.25
        comfort_w = weights.comfort if weights else 0.25

        total_time = route_metrics.get("total_time_mins", 60)
        total_cost = route_metrics.get("total_cost_inr", 200)
        walk_mins = route_metrics.get("walk_mins", 0)
        num_interchanges = route_metrics.get("num_interchanges", 0)
        legs = route_metrics.get("legs", [])

        # Speed score: inverse of time, normalized with softmax-like decay
        speed_score = math.exp(-total_time / 45.0)  # 45-min half-life

        # Cost score: inverse of cost, normalized
        cost_score = math.exp(-total_cost / 300.0)  # 300-INR half-life

        # Comfort score: based on walk time, interchanges, and mode comfort
        walk_penalty = math.exp(-walk_mins / 15.0)  # 15-min half-life
        interchange_penalty = math.exp(-num_interchanges / 2.0)
        mode_comfort = self._compute_mode_comfort(legs)
        comfort_score = walk_penalty * interchange_penalty * mode_comfort

        weighted = speed_w * speed_score + cost_w * cost_score + comfort_w * comfort_score

        return {
            "speed_score": round(speed_score, 4),
            "cost_score": round(cost_score, 4),
            "comfort_score": round(comfort_score, 4),
            "weighted_score": round(weighted, 4),
        }

    def _compute_mode_comfort(self, legs: List[Dict[str, Any]]) -> float:
        """Aggregate comfort across legs (weighted by duration)."""
        if not legs:
            return 0.5
        total_duration = sum(leg.get("duration_mins", 0) for leg in legs)
        if total_duration == 0:
            return 0.5
        weighted_comfort = 0.0
        for leg in legs:
            mode = leg.get("mode", "walk")
            comfort = self._comfort_mode_map.get(mode, 0.5)
            weight = leg.get("duration_mins", 0) / total_duration
            weighted_comfort += comfort * weight
        return round(weighted_comfort, 4)

    # ------------------------------------------------------------------ #
    # Profile auto-learning
    # ------------------------------------------------------------------ #
    def learn_from_trip(
        self,
        user_profile: UserProfile,
        chosen_route_metrics: Dict[str, Any],
        alternative_routes: List[Dict[str, Any]],
    ) -> UserProfile:
        """
        Auto-learn user preferences from a chosen trip vs. alternatives.

        If the user consistently picks faster routes, increase speed weight.
        If they pick cheaper routes, increase cost weight.
        If they pick more comfortable routes, increase comfort weight.

        Returns an updated UserProfile (caller must persist).
        """
        chosen_speed = chosen_route_metrics.get("total_time_mins", 60)
        chosen_cost = chosen_route_metrics.get("total_cost_inr", 200)
        chosen_comfort = self._compute_mode_comfort(chosen_route_metrics.get("legs", []))

        # Compare against alternatives to determine relative preference
        speed_better = 0
        cost_better = 0
        comfort_better = 0

        for alt in alternative_routes:
            alt_speed = alt.get("total_time_mins", 60)
            alt_cost = alt.get("total_cost_inr", 200)
            alt_comfort = self._compute_mode_comfort(alt.get("legs", []))

            if chosen_speed < alt_speed:
                speed_better += 1
            if chosen_cost < alt_cost:
                cost_better += 1
            if chosen_comfort > alt_comfort:
                comfort_better += 1

        total_comparisons = len(alternative_routes)
        if total_comparisons == 0:
            return user_profile

        # Adjust weights toward the preferred objective
        adjustment = 0.05
        new_speed = min(0.9, max(0.1, user_profile.objective_weights.speed + adjustment * (speed_better / total_comparisons - 0.33)))
        new_cost = min(0.9, max(0.1, user_profile.objective_weights.cost + adjustment * (cost_better / total_comparisons - 0.33)))
        new_comfort = min(0.9, max(0.1, user_profile.objective_weights.comfort + adjustment * (comfort_better / total_comparisons - 0.33)))

        # Renormalize to sum to 1.0
        total = new_speed + new_cost + new_comfort
        new_speed /= total
        new_cost /= total
        new_comfort /= total

        updated = user_profile.model_copy(
            update={
                "objective_weights": ObjectiveWeights(
                    speed=round(new_speed, 3),
                    cost=round(new_cost, 3),
                    comfort=round(new_comfort, 3),
                )
            }
        )
        return updated
