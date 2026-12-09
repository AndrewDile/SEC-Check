"""Which users belong to which teams, as stored in the Core API database.

Teams and their members are both kept by the Core API: /teams NEW, DELETE, GET (with
Members), ADD_USER and REMOVE_USER, and /users LIST/GET (each user's Teams). The Core API's
/reset (and every new test session) puts back the default memberships.

Handlers only call the methods here, so where memberships come from stays in one place.
"""

from __future__ import annotations

from typing import Dict, List

from .core_client import CoreClient


class Memberships:
    def __init__(self, core: CoreClient):
        self.core = core

    def members(self) -> Dict[str, List[str]]:
        """team -> users, for every team that has members (one /users LIST call)."""
        out: Dict[str, List[str]] = {}
        for user in self.core.user_list(None):
            for team in user.get("Teams") or []:
                out.setdefault(team, []).append(user["Username"])
        return out

    def members_of(self, team: str) -> List[str]:
        """The team's members, in the order they joined. Raises TEAM_DNE if there's no such team."""
        return list(self.core.team_get(None, team).get("Members") or [])

    def add(self, team: str, user: str) -> None:
        self.core.team_add_user(None, team, user)

    def remove(self, team: str, user: str) -> None:
        self.core.team_remove_user(None, team, user)
