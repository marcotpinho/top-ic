"""Validated, explicit physical inputs and search settings."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Config:
    seed: int = 42
    evaluation_workers: int = 1
    evaluation_batch_size: int = 8
    evaluation_cache_size: int = 4096
    route_cache_size: int = 4096
    incremental_evaluation: bool = True
    verify_incremental: bool = False
    max_seconds: float = 30.0
    max_evaluations: int = 2000
    max_iterations: int = 100
    initialization_budget_fraction: float = 0.2
    neighborhood_hv_tau: float = 0.0
    neighborhood_max_passes: int = 3
    kinematic_refinement_interval: int = 3
    archive_size: int = 100
    headings: int = 8
    eps_reward: float = 1.0
    eps_time: float = 0.1
    speed_fractions: tuple[float, ...] = (0.1, 0.25, 0.5, 0.75, 1.0)
    velocity_segment_lengths: tuple[int, ...] = (2, 3)
    disabled: tuple[str, ...] = ()
    comm_range: float = 2.0
    rssi_threshold: float | None = None
    rssi_tx_power: float = -30.0
    rssi_path_loss_exponent: float = 2.0
    rssi_min_distance: float = 0.1
    recurrence_bound: float = 5.0
    relay_policy: str = "full"
    free_moves_enabled: bool = True
    optimize_velocities: bool = True
    dominated_archive_size: int = 100
    pool_max_age: int = 5
    communication_repair_rounds: int = 3
    communication_repair_enabled: bool = True
    pool_enabled: bool = True
    pool_selection_enabled: bool = True
    selection_policy: str = "elite_mixture"
    elite_selection_probability: float = 0.3
    pool_selection_probability: float = 0.3
    elite_cooldown_after: int = 3
    elite_cooldown_iterations: int = 3
    waypoint_workspace: tuple[float, float, float, float] | None = None
    waypoint_steps: tuple[float, ...] = (1.0, 0.25)
    neighborhood_candidates: int = 120
    free_segment_radius: float | None = None  # Lateral offset bound; None uses R.
    recreate_sample_slots: int = 8
    recreate_noise_scale: float = 1.0
    shake_candidate_prefix: int = 200  # Maximum candidates inspected in a shake.
    relay_radius_fractions: tuple[float, ...] = (0.5, 1.0, 1.5, 2.0)  # Of R.
    geometry_tolerance: float = 1e-9
    contact_tolerance: float = 2e-7
    numerical_tolerance: float = 1e-13
    budget_tolerance: float = 1e-7
    batch_eval: bool = False
    batch_neighborhoods: bool = False
    verify_batch_eval: bool = False
    batch_verify_fraction: float = 0.0
    ruin_recreate_enabled: bool = True
    structural_decoder: bool = False
    objective_mode: str = "reward_time"
    route_only: bool = False
    contact_kernel: str = "python"

    @property
    def communication_rssi_threshold(self) -> float:
        from ...core.evaluation.rssi import rssi

        return self.rssi_threshold if self.rssi_threshold is not None else rssi(self.comm_range, self.rssi_tx_power, self.rssi_path_loss_exponent, self.rssi_min_distance)

    @property
    def contact_rssi_threshold(self) -> float:
        from ...core.evaluation.rssi import rssi

        return rssi(self.comm_range)

    def __post_init__(self):
        if self.route_only:
            object.__setattr__(self, "free_moves_enabled", False)
            object.__setattr__(self, "optimize_velocities", False)
            object.__setattr__(self, "structural_decoder", True)
        if self.objective_mode not in ("reward_time", "reward_length", "reward_only"):
            raise ValueError("Unsupported objective mode")
        if self.contact_kernel not in ("python", "numba"):
            raise ValueError("Contact kernel must be python or numba")
        if self.relay_policy not in ("direct", "simultaneous", "full"):
            raise ValueError("Relay policy must be direct, simultaneous, or full")
        # JSON arrays must not leave mutable containers inside a frozen config.
        for name in (
            "speed_fractions",
            "velocity_segment_lengths",
            "disabled",
            "waypoint_steps",
            "relay_radius_fractions",
        ):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if self.waypoint_workspace is not None:
            object.__setattr__(
                self, "waypoint_workspace", tuple(self.waypoint_workspace)
            )
        if not isfinite(self.max_seconds) or not 0 < self.max_seconds <= 3600:
            raise ValueError("Runtime limit must be in (0,3600] seconds")
        if (
            min(
                self.max_evaluations,
                self.evaluation_workers,
                self.evaluation_batch_size,
                self.evaluation_cache_size,
                self.route_cache_size,
                self.max_iterations,
                self.neighborhood_max_passes,
                self.kinematic_refinement_interval,
                self.archive_size,
                self.dominated_archive_size,
                self.headings,
                self.neighborhood_candidates,
                self.recreate_sample_slots,
            )
            <= 0
        ):
            raise ValueError("Search counts must be positive")
        if self.pool_max_age < 0 or self.communication_repair_rounds < 0:
            raise ValueError("Pool age and repair rounds must be nonnegative")
        if self.selection_policy not in (
            "elite_mixture",
            "nd_count",
            "legacy_fraction",
        ):
            raise ValueError("Unknown archive selection policy")
        if (
            not isfinite(self.elite_selection_probability)
            or not isfinite(self.pool_selection_probability)
            or self.elite_selection_probability < 0
            or self.pool_selection_probability < 0
            or self.elite_selection_probability + self.pool_selection_probability > 1
        ):
            raise ValueError(
                "Elite and pool probabilities must be nonnegative and sum to at most 1"
            )
        if self.elite_cooldown_after < 1 or self.elite_cooldown_iterations < 0:
            raise ValueError("Elite cooldown parameters must be nonnegative")
        if not isfinite(self.neighborhood_hv_tau) or self.neighborhood_hv_tau < 0:
            raise ValueError("Neighborhood hypervolume threshold must be nonnegative")
        if (
            not isfinite(self.batch_verify_fraction)
            or not 0 <= self.batch_verify_fraction <= 1
        ):
            raise ValueError("Batch verification fraction must be in [0,1]")
        if (
            not isfinite(self.initialization_budget_fraction)
            or not 0 < self.initialization_budget_fraction < 1
        ):
            raise ValueError("Initialization budget fraction must be in (0,1)")
        if not isfinite(self.recreate_noise_scale) or self.recreate_noise_scale < 0:
            raise ValueError("Recreate noise scale must be finite and nonnegative")
        if self.free_segment_radius is not None and (
            not isfinite(self.free_segment_radius) or self.free_segment_radius <= 0
        ):
            raise ValueError("Free segment radius must be positive and finite")
        if self.shake_candidate_prefix <= 0:
            raise ValueError("Neighborhood limits must be positive")
        if any(
            not isfinite(fraction) or fraction <= 0
            for fraction in self.relay_radius_fractions
        ):
            raise ValueError("Relay radius fractions must be positive and finite")
        if any(
            value <= 0 or not isfinite(value)
            for value in (
                self.geometry_tolerance,
                self.contact_tolerance,
                self.numerical_tolerance,
                self.budget_tolerance,
            )
        ):
            raise ValueError("Tolerances must be positive and finite")
        if not all(isfinite(e) and e > 0 for e in (self.eps_reward, self.eps_time)):
            raise ValueError("Epsilon widths must be positive and finite")
        if (
            not isfinite(self.comm_range)
            or self.comm_range <= 0
            or self.recurrence_bound < 0
            or self.recurrence_bound != self.recurrence_bound
        ):
            raise ValueError("Communication range must be positive and window nonnegative")
        if self.rssi_threshold is not None and not isfinite(self.rssi_threshold):
            raise ValueError("RSSI threshold must be finite")
        if any(
            not isfinite(value) or value <= 0
            for value in (self.rssi_path_loss_exponent, self.rssi_min_distance)
        ):
            raise ValueError("RSSI parameters must be positive and finite")
        if not isfinite(self.rssi_tx_power):
            raise ValueError("RSSI transmit power must be finite")
        if self.rssi_threshold is not None:
            from ...core.evaluation.rssi import distance_at_rssi, rssi

            maximum = rssi(0, self.rssi_tx_power, self.rssi_path_loss_exponent, self.rssi_min_distance)
            if self.rssi_threshold > maximum:
                raise ValueError("RSSI threshold exceeds the model's maximum received signal")
            object.__setattr__(self, "comm_range", distance_at_rssi(self.rssi_threshold, self.rssi_tx_power, self.rssi_path_loss_exponent, self.rssi_min_distance))
        if not all(isfinite(s) and s > 0 for s in self.waypoint_steps):
            raise ValueError("Neighborhood step sizes must be positive")
        if self.waypoint_workspace is not None and (
            len(self.waypoint_workspace) != 4
            or not all(isfinite(x) for x in self.waypoint_workspace)
            or not (
                self.waypoint_workspace[0] < self.waypoint_workspace[1]
                and self.waypoint_workspace[2] < self.waypoint_workspace[3]
            )
        ):
            raise ValueError("Workspace must be xmin,xmax,ymin,ymax")
        if not self.speed_fractions or any(
            not isfinite(f) or not 0.1 <= f <= 1 for f in self.speed_fractions
        ):
            raise ValueError("Speed fractions must be in [0.1,1]")
        if (
            not self.velocity_segment_lengths
            or any(
                not isinstance(length, int) or length < 2
                for length in self.velocity_segment_lengths
            )
            or len(set(self.velocity_segment_lengths))
            != len(self.velocity_segment_lengths)
        ):
            raise ValueError("Velocity segment lengths must be distinct integers >= 2")
