from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from vivacode.ai.provider import Message, Task

_TASK_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_PROMPT_FILE_RE = re.compile(r"^(?P<task>[a-z][a-z0-9_]*)\.v(?P<version>[1-9][0-9]*)\.md$")
_SECTION_RE = re.compile(r"(?im)^## (System|Data)\s*$")
_DATA_MARKER = "{{data}}"
_DATA_START = "<STUDENT_DATA>"
_DATA_END = "</STUDENT_DATA>"
_DATA_DELIMITER_RE = re.compile(r"</?STUDENT_DATA\b[^>]*>", re.IGNORECASE)


class PromptError(ValueError):
    """A prompt file is missing or does not follow the versioned prompt format."""


@dataclass(frozen=True)
class Prompt:
    task: Task
    version: int
    system: str
    data_template: str

    @property
    def version_label(self) -> str:
        return f"v{self.version}"

    def build_messages(self, data: str) -> list[Message]:
        if not isinstance(data, str):
            raise TypeError("Prompt data must be text")
        escaped_data = _DATA_DELIMITER_RE.sub(
            lambda match: match.group().replace("<", "&lt;").replace(">", "&gt;"),
            data,
        )
        delimited_data = f"{_DATA_START}\n{escaped_data}\n{_DATA_END}"
        data_message = self.data_template.replace(_DATA_MARKER, delimited_data, 1)
        return [
            {"role": "system", "content": self.system},
            {"role": "user", "content": data_message},
        ]


def prompt_folder() -> Path:
    """`backend/prompts`, next to the source or, in the production image, in /app."""
    candidates = (Path(__file__).resolve().parents[3] / "prompts", Path.cwd() / "prompts")
    for folder in candidates:
        if any(folder.glob("*.v*.md")):
            return folder
    raise PromptError(
        "The AI prompts were not found. Start the backend from the backend folder "
        f"(looked in {' and '.join(str(folder) for folder in candidates)})."
    )


class PromptLoader:
    """Load task prompts from `backend/prompts/<task>.v<N>.md`."""

    def __init__(self, prompt_dir: Path | str | None = None) -> None:
        self.prompt_dir = Path(prompt_dir) if prompt_dir is not None else prompt_folder()

    def load(self, task: Task, version: int | None = None) -> Prompt:
        if not _TASK_RE.fullmatch(task):
            raise ValueError(f"Invalid prompt task name: {task!r}")
        if version is not None and version < 1:
            raise ValueError("Prompt version must be positive")

        candidates: list[tuple[int, Path]] = []
        for path in self.prompt_dir.glob(f"{task}.v*.md"):
            match = _PROMPT_FILE_RE.fullmatch(path.name)
            if match is not None and match.group("task") == task:
                candidate_version = int(match.group("version"))
                if version is None or candidate_version == version:
                    candidates.append((candidate_version, path))
        if not candidates:
            label = f"{task}.v{version}.md" if version is not None else f"{task}.v<N>.md"
            raise PromptError(f"No prompt found matching {label} in {self.prompt_dir}")

        selected_version, selected_path = max(candidates, key=lambda item: item[0])
        content = selected_path.read_text(encoding="utf-8")
        sections = list(_SECTION_RE.finditer(content))
        if len(sections) != 2 or [match.group(1).lower() for match in sections] != [
            "system",
            "data",
        ]:
            raise PromptError(
                f"{selected_path.name} must contain exactly one '## System' section "
                "followed by one '## Data' section"
            )

        system = content[sections[0].end() : sections[1].start()].strip()
        data_template = content[sections[1].end() :].strip()
        if not system:
            raise PromptError(f"{selected_path.name} has an empty System section")
        if data_template.count(_DATA_MARKER) != 1:
            raise PromptError(
                f"{selected_path.name} Data section must contain {_DATA_MARKER} exactly once"
            )
        return Prompt(
            task=task,
            version=selected_version,
            system=system,
            data_template=data_template,
        )


def load_prompt(task: Task, version: int | None = None) -> Prompt:
    """Load the latest prompt version for a task, or a requested version."""
    return PromptLoader().load(task, version)
