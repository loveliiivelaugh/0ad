from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class EconomyTargetState:
    wood: int = 3
    food: int = 1
    stone: int = 0
    metal: int = 0


@dataclass
class MilitaryTargetState:
    train_template: str = "units/spart/infantry_spearman_b"
    desired_combat_units: int = 6
    attack_threshold: int = 4


@dataclass
class SquadAssignment:
    squad_id: str
    role: str
    unit_ids: list[int] = field(default_factory=list)
    target_id: int | None = None
    status: str = "idle"


@dataclass
class AttackIntent:
    enabled: bool = False
    squad_id: str | None = None
    target_id: int | None = None
    target_template: str | None = None
    rationale: str | None = None


@dataclass
class AttackCommitmentState:
    target_id: int | None = None
    target_template: str | None = None
    last_distance: float | None = None
    stalled_turns: int = 0
    status: str = "idle"


@dataclass
class GoalState:
    active_goal: str = "stabilize the economy, grow the army, and pressure the enemy"
    current_mode: str = "opening"
    mission_phase: str = "opening"
    priorities: list[str] = field(default_factory=lambda: [
        "keep workers productive",
        "maintain unit production",
        "prefer safe military pressure over idle time",
    ])
    subgoals: list[str] = field(default_factory=list)
    explicit_directives: list[str] = field(default_factory=list)
    cooldowns: dict[str, int] = field(default_factory=dict)
    economy_targets: EconomyTargetState = field(default_factory=EconomyTargetState)
    military_targets: MilitaryTargetState = field(default_factory=MilitaryTargetState)

    def snapshot(self):
        return asdict(self)


@dataclass
class BrainMemory:
    turn_index: int = 0
    last_mode: str = "opening"
    last_attack_target_id: int | None = None
    last_attack_turn: int | None = None
    last_attack_unit_ids: list[int] = field(default_factory=list)
    last_defend_target_id: int | None = None
    last_defend_turn: int | None = None
    last_defend_unit_ids: list[int] = field(default_factory=list)
    last_gather_target_id: int | None = None
    last_gather_turn: int | None = None
    last_gather_unit_ids: list[int] = field(default_factory=list)
    last_train_template: str | None = None
    last_construct_template: str | None = None
    last_construct_position: list[float] | None = None
    last_construct_turn: int | None = None
    last_construct_unit_ids: list[int] = field(default_factory=list)
    pending_builds: list[dict] = field(default_factory=list)
    recent_decisions: list[dict] = field(default_factory=list)
    recent_failures: list[str] = field(default_factory=list)
    squads: list[SquadAssignment] = field(default_factory=list)
    attack_intent: AttackIntent = field(default_factory=AttackIntent)
    attack_commitment: AttackCommitmentState = field(default_factory=AttackCommitmentState)
    planner_notes: list[str] = field(default_factory=list)
    last_supervisor_directive: dict | None = None

    def remember_decisions(self, decisions: list[dict], limit: int = 12):
        self.recent_decisions.extend(decisions)
        if len(self.recent_decisions) > limit:
            self.recent_decisions = self.recent_decisions[-limit:]

    def remember_planner_note(self, note: str, limit: int = 8):
        self.planner_notes.append(note)
        if len(self.planner_notes) > limit:
            self.planner_notes = self.planner_notes[-limit:]

    def snapshot(self):
        return asdict(self)
