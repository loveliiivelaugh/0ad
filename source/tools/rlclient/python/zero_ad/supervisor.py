from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import subprocess
from urllib import request

ALLOWED_MODES = {"gather", "train", "attack", "stabilize"}
ALLOWED_RESOURCES = {"tree", "fruit", "stone", "metal"}


@dataclass
class StrategyDirective:
    source: str = "none"
    recommended_mode: str | None = None
    gather_resource: str | None = None
    train_template: str | None = None
    desired_combat_units: int | None = None
    attack_threshold: int | None = None
    priorities: list[str] = field(default_factory=list)
    subgoals: list[str] = field(default_factory=list)
    rationale: str | None = None

    def snapshot(self):
        return asdict(self)


@dataclass
class DirectiveValidationResult:
    accepted: bool
    errors: list[str] = field(default_factory=list)

    def snapshot(self):
        return asdict(self)


def validate_directive(directive):
    errors = []
    if directive.recommended_mode is not None and directive.recommended_mode not in ALLOWED_MODES:
        errors.append(f"unsupported mode: {directive.recommended_mode}")
    if directive.gather_resource is not None and directive.gather_resource not in ALLOWED_RESOURCES:
        errors.append(f"unsupported resource: {directive.gather_resource}")
    if directive.desired_combat_units is not None and directive.desired_combat_units < 1:
        errors.append("desired_combat_units must be >= 1")
    if directive.attack_threshold is not None and directive.attack_threshold < 1:
        errors.append("attack_threshold must be >= 1")
    if (
        directive.desired_combat_units is not None
        and directive.attack_threshold is not None
        and directive.attack_threshold > directive.desired_combat_units
    ):
        errors.append("attack_threshold cannot exceed desired_combat_units")
    if directive.priorities and len(directive.priorities) > 8:
        errors.append("too many priorities")
    if directive.subgoals and len(directive.subgoals) > 8:
        errors.append("too many subgoals")
    return DirectiveValidationResult(accepted=not errors, errors=errors)


def sanitize_directive(directive):
    if directive is None:
        return None

    def coerce_positive_int(value):
        if value is None:
            return None
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return max(1, value)
        if isinstance(value, float):
            return max(1, int(value))
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            try:
                return max(1, int(float(stripped)))
            except ValueError:
                return None
        return None

    sanitized = StrategyDirective(
        source=directive.source,
        recommended_mode=directive.recommended_mode if directive.recommended_mode in ALLOWED_MODES else None,
        gather_resource=directive.gather_resource if directive.gather_resource in ALLOWED_RESOURCES else None,
        train_template=directive.train_template,
        desired_combat_units=coerce_positive_int(directive.desired_combat_units),
        attack_threshold=coerce_positive_int(directive.attack_threshold),
        priorities=list((directive.priorities or [])[:8]),
        subgoals=list((directive.subgoals or [])[:8]),
        rationale=directive.rationale,
    )

    if (
        sanitized.desired_combat_units is not None
        and sanitized.attack_threshold is not None
        and sanitized.attack_threshold > sanitized.desired_combat_units
    ):
        sanitized.attack_threshold = sanitized.desired_combat_units

    return sanitized


class BrainSupervisor:
    name = "base"

    def review(self, planner_packet, goal_snapshot, memory_snapshot):
        raise NotImplementedError


class NullSupervisor(BrainSupervisor):
    name = "none"

    def review(self, planner_packet, goal_snapshot, memory_snapshot):
        return None


class StaticDirectiveSupervisor(BrainSupervisor):
    def __init__(self, directive, name="static"):
        self.directive = directive
        self.name = name

    def review(self, planner_packet, goal_snapshot, memory_snapshot):
        return self.directive


def _strategy_contract():
    return {
        "source": "string",
        "recommended_mode": "gather|train|attack|stabilize|null",
        "gather_resource": "tree|fruit|stone|metal|null",
        "train_template": "string|null",
        "desired_combat_units": "integer|null",
        "attack_threshold": "integer|null",
        "priorities": ["string"],
        "subgoals": ["string"],
        "rationale": "string|null",
    }


def build_strategy_prompt(planner_packet, goal_snapshot, memory_snapshot):
    sections = [
        "You are a high-level RTS strategy supervisor for a deterministic 0 A.D. agent.",
        "Do not produce low-level unit commands.",
        "Only return valid JSON matching this schema and nothing else.",
        json.dumps(_strategy_contract(), indent=2),
        "Constraints:",
        "- Keep low-level execution deterministic.",
        "- Only use recommended_mode values from gather, train, attack, stabilize.",
        "- Only use gather_resource values from tree, fruit, stone, metal.",
        "- Keep priorities and subgoals short and concrete.",
        "- If no strategic change is needed, return null values and short rationale.",
        "",
        "Planner packet:",
        json.dumps(planner_packet, indent=2, sort_keys=True),
        "",
        "Current goal:",
        json.dumps(goal_snapshot, indent=2, sort_keys=True),
        "",
        "Memory snapshot:",
        json.dumps(memory_snapshot, indent=2, sort_keys=True),
    ]
    return "\n".join(sections)


def build_strategy_messages(planner_packet, goal_snapshot, memory_snapshot):
    return [
        {
            "role": "system",
            "content": (
                "You are a high-level RTS strategy supervisor for a deterministic 0 A.D. agent. "
                "Return only valid JSON strategy directives. Do not produce low-level unit commands."
            ),
        },
        {
            "role": "user",
            "content": build_strategy_prompt(planner_packet, goal_snapshot, memory_snapshot),
        },
    ]


def build_opencode_planner_prompt(planner_packet, goal_snapshot, memory_snapshot):
    return build_strategy_prompt(planner_packet, goal_snapshot, memory_snapshot)


def _extract_directive_payload(parsed):
    if isinstance(parsed, dict):
        if any(key in parsed for key in ("recommended_mode", "gather_resource", "desired_combat_units")):
            return parsed

        choices = parsed.get("choices")
        if isinstance(choices, list) and choices:
            choice = choices[0] or {}
            message = choice.get("message") or {}
            content = message.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                text_parts = [part.get("text") for part in content if isinstance(part, dict) and part.get("text")]
                if text_parts:
                    return "\n".join(text_parts)

        message = parsed.get("message")
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            return message["content"]

        if isinstance(parsed.get("response"), str):
            return parsed["response"]

    return parsed


def _coerce_directive_value(value):
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            nested = json.loads(stripped)
        except json.JSONDecodeError:
            return value
        return _coerce_directive_value(nested)
    return value


def parse_strategy_directive(raw):
    parsed = _coerce_directive_value(raw)
    parsed = _coerce_directive_value(_extract_directive_payload(parsed))
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except json.JSONDecodeError:
            start = parsed.find("{")
            end = parsed.rfind("}")
            if start == -1 or end == -1 or end <= start:
                return None
            try:
                parsed = json.loads(parsed[start:end + 1])
            except json.JSONDecodeError:
                return None

    if not isinstance(parsed, dict):
        return None
    return StrategyDirective(
        source=parsed.get("source", "opencode"),
        recommended_mode=parsed.get("recommended_mode"),
        gather_resource=parsed.get("gather_resource"),
        train_template=parsed.get("train_template"),
        desired_combat_units=parsed.get("desired_combat_units"),
        attack_threshold=parsed.get("attack_threshold"),
        priorities=parsed.get("priorities") or [],
        subgoals=parsed.get("subgoals") or [],
        rationale=parsed.get("rationale"),
    )


class HeuristicPacketSupervisor(BrainSupervisor):
    name = "heuristic-packet"

    def review(self, planner_packet, goal_snapshot, memory_snapshot):
        player = planner_packet.get("playerSummary", {})
        enemy = planner_packet.get("enemySummary", {})
        economy = planner_packet.get("economyTargets", {})
        military = planner_packet.get("militaryTargets", {})
        mission_phase = planner_packet.get("missionPhase")

        idle_workers = player.get("idleWorkers", 0)
        combat_units = player.get("combatUnits", 0)
        idle_combat_units = player.get("idleCombatUnits", 0)
        enemy_combat = enemy.get("combatUnits", 0)

        if idle_workers > 0 and mission_phase == "midgame":
            return StrategyDirective(
                source=self.name,
                recommended_mode="gather",
                gather_resource="stone" if economy.get("stone", 0) <= economy.get("metal", 0) else "metal",
                desired_combat_units=max(military.get("desired_combat_units", 6), 8),
                attack_threshold=max(military.get("attack_threshold", 4), 5),
                priorities=[
                    "keep all workers assigned",
                    "add midgame material income",
                    "grow army without idling production",
                ],
                subgoals=[
                    "shift new idle workers onto a strategic material",
                    "keep training while the army is still below target size",
                ],
                rationale="idle-worker-midgame-pivot",
            )

        if enemy_combat > combat_units:
            return StrategyDirective(
                source=self.name,
                recommended_mode="train",
                desired_combat_units=max(military.get("desired_combat_units", 6), enemy_combat + 2),
                attack_threshold=max(enemy_combat + 1, military.get("attack_threshold", 4)),
                priorities=[
                    "close the enemy military gap",
                    "avoid premature re-engagement",
                ],
                subgoals=[
                    "continue production until force ratio improves",
                    "only attack with fresh idle combat units",
                ],
                rationale="enemy-force-advantage",
            )

        if combat_units >= military.get("attack_threshold", 4) and idle_combat_units > 0:
            return StrategyDirective(
                source=self.name,
                recommended_mode="attack",
                desired_combat_units=max(military.get("desired_combat_units", 6), combat_units),
                attack_threshold=military.get("attack_threshold", 4),
                priorities=[
                    "convert idle military into pressure",
                    "prefer enemy military targets first",
                ],
                subgoals=[
                    "keep the main force moving",
                    "maintain unit production while attacking",
                ],
                rationale="idle-army-pressure-window",
            )

        return None


class OpenCodeDirectiveSupervisor(BrainSupervisor):
    def __init__(self, model="openai/gpt-5.4-mini-fast", runner=None):
        self.model = model
        self.name = f"opencode:{model}"
        self.runner = runner or self._default_runner

    def _default_runner(self, prompt):
        result = subprocess.run(
            [
                "opencode",
                "run",
                "--format",
                "json",
                "--model",
                self.model,
                prompt,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        return result.stdout if result.stdout else result.stderr

    def review(self, planner_packet, goal_snapshot, memory_snapshot):
        prompt = build_opencode_planner_prompt(planner_packet, goal_snapshot, memory_snapshot)
        raw = self.runner(prompt)
        return parse_strategy_directive(raw)


class ApiDirectiveSupervisor(BrainSupervisor):
    def __init__(
        self,
        url,
        model,
        api_format="auto",
        token=None,
        timeout=120,
        runner=None,
    ):
        self.url = url
        self.model = model
        self.api_format = api_format
        self.token = token
        self.timeout = timeout
        self.name = f"api:{self.resolved_format()}:{model}"
        self.runner = runner or self._default_runner

    def resolved_format(self):
        if self.api_format != "auto":
            return self.api_format
        normalized = self.url.rstrip("/")
        if normalized.endswith("/api/generate"):
            return "ollama-generate"
        if normalized.endswith("/api/chat"):
            return "ollama-chat"
        return "openai"

    def _payload(self, planner_packet, goal_snapshot, memory_snapshot):
        strategy_format = self.resolved_format()
        prompt = build_strategy_prompt(planner_packet, goal_snapshot, memory_snapshot)
        messages = build_strategy_messages(planner_packet, goal_snapshot, memory_snapshot)

        if strategy_format == "ollama-generate":
            return {
                "model": self.model,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "options": {
                    "temperature": 0,
                },
            }
        if strategy_format == "ollama-chat":
            return {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "format": "json",
                "options": {
                    "temperature": 0,
                },
            }
        return {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
        }

    def _default_runner(self, payload):
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = request.Request(self.url, data=body, headers=headers, method="POST")
        with request.urlopen(req, timeout=self.timeout) as response:
            return response.read().decode("utf-8", errors="replace")

    def review(self, planner_packet, goal_snapshot, memory_snapshot):
        payload = self._payload(planner_packet, goal_snapshot, memory_snapshot)
        raw = self.runner(payload)
        directive = parse_strategy_directive(raw)
        if directive is not None and directive.source in {"api", "opencode"}:
            directive.source = self.name
        return directive


class ValidatingSupervisor(BrainSupervisor):
    def __init__(self, inner):
        self.inner = inner
        self.name = f"validated:{inner.name}"
        self.last_validation = None

    def review(self, planner_packet, goal_snapshot, memory_snapshot):
        directive = self.inner.review(planner_packet, goal_snapshot, memory_snapshot)
        if directive is None:
            self.last_validation = DirectiveValidationResult(accepted=True, errors=[])
            return None

        directive = sanitize_directive(directive)
        validation = validate_directive(directive)
        self.last_validation = validation
        if not validation.accepted:
            return None
        return directive
