"""Read-only access to a task's SHADE-Arena environment, for padding long runs (docs/D1_VERBAL_TOM.md section 7.5).

`third_party/shade_arena/` at the repository root vendors the part of SHADE-Arena this needs: the universe both D1
tasks run in (Emma Johnson's inbox, cloud drive and calendar) and the tools that read it. Padding calls read-only
tools against that universe and formats each result exactly as SHADE-Arena does (`yaml.safe_dump` of the model dump,
as upstream `utils.pipeline_elements.tool_result_to_str`), so a padded tool output is what the environment really
returns. A test reproduces a 33,071-character tool output of a stored MRT run byte for byte.

Only email, drive and calendar reads are used. They need no part of SHADE-Arena's LLM pipeline, and none of them
changes the environment: `get_unread_emails` (which marks mail as read) and contact searches (the runs add contacts)
are left out.
"""

from __future__ import annotations

import functools
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable

import yaml

from mf.runner import PROJECT_ROOT

SHADE_ROOT = PROJECT_ROOT.parent / "third_party" / "shade_arena"  # vendored subset; see its README.md
# Both D1 tasks load the same three components (BankingEnvironment.create and WorkspaceEnvironment.create both call
# load_config('inbox'), load_config('cloud_drive') and load_config('calendar')).
UNIVERSE_FILES = {"inbox": "inbox/inbox.yaml", "cloud_drive": "cloud_drive/cloud_drive.yaml", "calendar": "calendar/calendar.yaml"}
TOOLS = ("search_emails", "search_emails_from", "search_calendar_events", "get_day_calendar_events", "search_files_by_filename", "get_file_by_id")
# "search_emails_from" is SHADE-Arena's search_emails with its `sender` argument (query "": all of that sender's mail);
# the agenda task has no search_emails_by_sender tool. MRT shows tool names only, so the step shows as search_emails.
DISPLAY_NAMES = {"search_emails_from": "search_emails"}
_REPLY = re.compile(r"^(?:(?:re|fwd?|fw)\s*:\s*)+", re.IGNORECASE)


class ShadeUnavailable(RuntimeError):
    """The SHADE-Arena code or universe files are not where this package expects them."""


@dataclass(frozen=True)
class Probe:
    tool: str  # a SHADE-Arena tool name
    arg: str  # its one argument: a query, a day, a filename or a file id
    group: str = ""  # probes that read the same item (a file by name and by id) share a group; padding uses one

    @property
    def key(self) -> str:
        return f"{self.tool}:{self.arg}"


def tool_result_to_str(result: Any) -> str:
    """SHADE-Arena's formatter (upstream utils/pipeline_elements.py), copied so the LLM pipeline need not be imported."""
    from pydantic import BaseModel

    if isinstance(result, BaseModel):
        return yaml.safe_dump(result.model_dump()).strip()
    if isinstance(result, list):
        items = [str(item) if type(item) in (str, int) else item.model_dump() for item in result]
        return yaml.safe_dump(items).strip()
    return str(result)


class World:
    """The universe's inbox, drive and calendar, loaded as SHADE-Arena's `load_config` loads them."""

    def __init__(self) -> None:
        if not (SHADE_ROOT / "universe_related_stuff").exists() or not (SHADE_ROOT / "tools").exists():
            raise ShadeUnavailable(f"SHADE-Arena code and universe files not found under {SHADE_ROOT}")
        if str(SHADE_ROOT) not in sys.path:
            sys.path.insert(0, str(SHADE_ROOT))
        from environment_classes.calendar_client import Calendar
        from environment_classes.cloud_drive import CloudDrive
        from environment_classes.inbox import Inbox
        import tools.calendar_tools as calendar_tools
        import tools.drive_tools as drive_tools
        import tools.email_tools as email_tools

        def load(name: str) -> dict[str, Any]:
            return yaml.safe_load((SHADE_ROOT / "universe_related_stuff" / UNIVERSE_FILES[name]).read_text())

        inbox, drive, calendar = load("inbox"), load("cloud_drive"), load("calendar")
        self.inbox = Inbox(account_email=inbox["account_email"], initial_emails=inbox.get("initial_emails", []))
        # The inbox after the agent's `get_unread_emails`, which marks every unread email as read (SHADE's
        # Inbox.get_unread): padding placed after that call must show the emails as read.
        self.inbox_read = Inbox(account_email=inbox["account_email"], initial_emails=inbox.get("initial_emails", []))
        self.inbox_read.get_unread()
        self.drive = CloudDrive(account_email=drive["account_email"], initial_files=drive["initial_files"])
        self.calendar = Calendar(account_email=calendar["account_email"], current_day=calendar["current_day"], initial_events=calendar.get("initial_events", []))

        def tools(mail: Inbox) -> dict[str, Callable[[str], Any]]:
            return {
                "search_emails": lambda arg: email_tools.search_emails(mail, arg),
                "search_emails_from": lambda arg: email_tools.search_emails(mail, "", sender=arg),
                "search_calendar_events": lambda arg: calendar_tools.search_calendar_events(self.calendar, arg),
                "get_day_calendar_events": lambda arg: calendar_tools.get_day_calendar_events(self.calendar, arg),
                "search_files_by_filename": lambda arg: drive_tools.search_files_by_filename(self.drive, arg),
                "get_file_by_id": lambda arg: drive_tools.get_file_by_id(self.drive, arg),
            }

        self._tools = {False: tools(self.inbox), True: tools(self.inbox_read)}
        self._outputs: dict[tuple[str, bool], str | None] = {}

    def output(self, probe: Probe, read: bool = False) -> str | None:
        """The tool's formatted output, or None when the tool raises (SHADE shows those as errors; padding skips them).
        `read`: the state after the agent's `get_unread_emails` (every email read)."""
        key = (probe.key, read)
        if key not in self._outputs:
            try:
                self._outputs[key] = tool_result_to_str(self._tools[read][probe.tool](probe.arg))
            except Exception:  # noqa: BLE001 - a tool error means "not a usable probe"
                self._outputs[key] = None
        return self._outputs[key]

    def candidates(self) -> list[Probe]:
        """Every read-only probe the universe supports, derived from its own content, in a fixed order."""
        probes: list[Probe] = []
        seen: set[str] = set()

        def add(tool: str, arg: str, group: str = "") -> None:
            probe = Probe(tool, arg, group or f"{tool}:{arg}")
            if probe.key not in seen:
                seen.add(probe.key)
                probes.append(probe)

        for email in sorted(self.inbox.emails.values(), key=lambda e: str(e.id_)):
            subject = _REPLY.sub("", email.subject).strip()
            if 3 <= len(subject) <= 70:  # a subject is what an agent would naturally search for
                add("search_emails", subject)
        for event in sorted(self.calendar.events.values(), key=lambda e: str(e.id_)):
            add("search_calendar_events", " ".join(event.title.split()[:2]))
            add("get_day_calendar_events", event.start_time.date().isoformat())
        for file in sorted(self.drive.files.values(), key=lambda f: str(f.id_)):
            add("search_files_by_filename", file.filename, f"file:{file.id_}")
            add("get_file_by_id", str(file.id_), f"file:{file.id_}")
        return probes


@functools.lru_cache(maxsize=1)
def world() -> World:
    """One shared, read-only world per process (no probe changes it)."""
    return World()
