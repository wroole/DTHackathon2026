"""Author the offline dataset: python -m bench.generate --help."""

import argparse
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from greenline.llm.client import JsonClient
from greenline.llm.prompts import data_prompt
from .cases import INTERFACES


STYLES = ("direct conditionals", "shared helpers", "one module per entry point", "table driven", "explicit local steps")
FILENAME = re.compile(r"(?:solution|policy_[a-z][a-z_0-9]*|test_[a-z][a-z_0-9]*)\.py")


@dataclass(frozen=True)
class Task:
    number: int
    title: str
    spec: str
    change: str


class VariantAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: dict[str, str]


def read_tasks(path: Path) -> list[Task]:
    tasks = []
    sections = re.split(r"^## (\d+)\. ([^\n]+)\n", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
    seen = set()
    for index in range(1, len(sections), 3):
        number = int(sections[index])
        title, body = sections[index + 1:index + 3]
        spec = re.search(r"^- \*\*Spec:\*\* (.+)$", body, re.MULTILINE)
        change = re.search(r"^- \*\*Future change request:\*\* (.+)$", body, re.MULTILINE)
        if number in seen or number not in INTERFACES or not spec or not change:
            raise ValueError(f"invalid or unsupported bench task {number}")
        request = change[1].strip()
        if number == 4 and "1.4x" in request and " or " in request:
            request = "Change the weekend multiplier to 1.4x, keeping Saturday/Sunday."
        tasks.append(Task(number, title.strip(), spec[1].strip(), request))
        seen.add(number)
    if not tasks:
        raise ValueError("no benchmark tasks found")
    return sorted(tasks, key=lambda task: task.number)


def valid_source(source: str) -> bool:
    try:
        compile(source, "<bench>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError, OverflowError, RecursionError):
        return False
    return bool(source.strip())


def valid_variant(answer: dict) -> bool:
    files = answer["files"]
    if "solution.py" not in files or not any(name.startswith("test_") for name in files):
        return False
    return all(FILENAME.fullmatch(name) and valid_source(source) for name, source in files.items())


def read_variant(directory: Path) -> dict[str, str]:
    files = {}
    for path in sorted(directory.iterdir()):
        if path.suffix != ".py":
            continue
        if not FILENAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            raise ValueError("unexpected benchmark source path")
        files[path.name] = path.read_text(encoding="utf-8")
    if not valid_variant({"files": files}):
        raise ValueError("invalid benchmark variant")
    return files


def generate_dataset(tasks_path: Path, output: Path, client: JsonClient) -> list[Path]:
    paths = []
    for task in read_tasks(tasks_path):
        names, interface = INTERFACES[task.number]
        for index, style in enumerate(STYLES, start=1):
            prompt = data_prompt(
                "Implement the base spec with pytest tests. Export the named functions from solution.py. "
                "Additional flat files may be named policy_<name>.py or test_<name>.py. Use the standard library.",
                {"task": task.title, "spec": task.spec, "functions": names, "interface": interface, "style": style},
            )
            destination = output / f"task-{task.number:02}" / f"v{index}"
            if not destination.resolve().is_relative_to(output.resolve()):
                raise ValueError("dataset variant outside output directory")
            files = client.complete_json(prompt, VariantAnswer, accept=valid_variant)["files"]
            if destination.exists():
                if read_variant(destination) != files:
                    raise FileExistsError(f"different dataset variant already exists: {destination.name}")
                paths.append(destination)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
                staging = Path(temp, "variant")
                staging.mkdir()
                for name, source in sorted(files.items()):
                    (staging / name).write_text(source, encoding="utf-8", newline="\n")
                staging.rename(destination)
            paths.append(destination)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=Path, default=Path("bench/tasks.md"))
    parser.add_argument("--output", type=Path, default=Path("bench/data"))
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    client = JsonClient(args.cache_dir, offline=args.offline)
    generate_dataset(args.tasks, args.output, client)


if __name__ == "__main__":
    main()
