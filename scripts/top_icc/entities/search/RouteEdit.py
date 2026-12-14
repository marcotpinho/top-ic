from dataclasses import dataclass


@dataclass(frozen=True)
class RouteEdit:
    agent: int
    first_changed_visit: int
    last_changed_visit: int
    first_changed_connector: int
    old_suffix_start: int
    new_suffix_start: int
