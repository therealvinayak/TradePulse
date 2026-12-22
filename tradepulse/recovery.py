"""Local recovery policy. Neither a model nor a socket acknowledgement can resolve an incident."""

from dataclasses import dataclass, field
from random import Random


@dataclass
class Verifier:
    subscription: int
    source_floor: int
    started: int
    streak: int = 0
    last: int | None = None

    def check(self, now, subscription, source, valid):
        if (
            not valid
            or subscription != self.subscription
            or now <= self.started
            or source <= self.source_floor
            or not 0 <= now - source <= 2
        ):
            self.streak = 0
            return False
        if self.last is not None and now - self.last > 3:
            self.streak = 0
        self.last = now
        self.source_floor = source
        self.streak += 1
        return self.streak >= 3


@dataclass
class Coordinator:
    seed: int
    state: str = "MONITORING"
    events: list = field(default_factory=list)
    attempts: int = 0
    subscription: int = 0
    verifier: Verifier | None = None
    retry_at: int = 0
    symptom: str = ""
    action: str = ""
    rejected: int = 0

    def record(self, now, state, detail):
        self.state = state
        self.events.append(dict(at=now, state=state, detail=detail))

    def detect(self, now, symptom, source, *, proposal=None, investigated=False):
        if self.state != "MONITORING" or symptom not in {"disconnect", "stale", "quality", "delay"}:
            return
        self.symptom = symptom
        self.record(now, "DETECTED", symptom)
        action = "reconnect" if symptom == "disconnect" else "resubscribe"
        if symptom == "delay" and (investigated or proposal is not None):
            if investigated:
                self.record(now, "INVESTIGATING", "Checked timing and transport evidence")
            if proposal in ("reconnect", "resubscribe"):
                action = proposal
            else:
                self.rejected += 1
                self.record(now, "FALLBACK", "No valid proposal. Using the rule policy.")
        self._execute(now, action, source)

    def _execute(self, now, action, source):
        if self.state not in {"DETECTED", "INVESTIGATING", "FALLBACK", "COOLDOWN"}:
            raise ValueError("Action outside recovery")
        if action not in {"resubscribe", "reconnect"} or self.attempts >= 2 or now < self.retry_at:
            raise ValueError("Action outside policy")
        self.attempts += 1
        self.subscription += 1
        self.action = action
        self.record(now, "RECOVERING", f"{action} · attempt {self.attempts} of 2")
        self.verifier = Verifier(self.subscription, source, now)
        self.record(now, "VERIFYING", "Require three fresh, advancing ticks")

    def timer(self, now, source):
        if self.state == "COOLDOWN" and now >= self.retry_at:
            self._execute(now, "reconnect", source)
        elif self.state == "VERIFYING" and now - self.verifier.started >= 10:
            if self.attempts >= 2:
                self.record(now, "ESCALATED", "Verification failed twice. Circuit open.")
            else:
                # There is only one retry. Seed the jitter for reproducible comparisons.
                delay = 2 + Random(self.seed).randint(0, 1)
                self.retry_at = now + delay
                self.record(now, "COOLDOWN", f"No verified recovery. Retry in {delay}s.")

    def observe(self, now, subscription, source, valid):
        if self.state == "VERIFYING" and self.verifier.check(now, subscription, source, valid):
            self.record(now, "RESOLVED", "Three fresh ticks verified on the new subscription")
