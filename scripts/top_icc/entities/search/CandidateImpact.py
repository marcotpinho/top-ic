from dataclasses import dataclass

from .RouteEdit import RouteEdit


@dataclass(frozen=True)
class CandidateImpact:
    edits: tuple[RouteEdit, ...]

    def for_agent(self, agent: int) -> RouteEdit | None:
        return next((edit for edit in self.edits if edit.agent == agent), None)

    @property
    def agents(self) -> tuple[int, ...]:
        return tuple(edit.agent for edit in self.edits)
