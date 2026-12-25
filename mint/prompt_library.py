"""Explicit local storage of two-part user prompts (never model settings or chat history)."""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import tempfile
import uuid


@dataclass(frozen=True)
class PromptProfile:
    name: str
    instruction: str
    task: str

    def __post_init__(self):
        if not all(isinstance(value, str) for value in (self.name, self.instruction, self.task)) or not self.name.strip():
            raise ValueError("invalid_profile")

    def encode(self):
        return json.dumps({"version": 1, **asdict(self)}, ensure_ascii=False, indent=2).encode("utf-8")

    @classmethod
    def decode(cls, raw):
        payload = json.loads(raw)
        if (not isinstance(payload, dict) or set(payload) != {"version", "name", "instruction", "task"}
                or type(payload["version"]) is not int or payload["version"] != 1):
            raise ValueError("invalid_profile")
        return cls(payload["name"], payload["instruction"], payload["task"])


def library_path():
    # Outside application/updates and the indexed Wiki. No directory is made on read.
    return Path.home() / ".mint" / "prompt-library"


class PromptLibrary:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else library_path()

    def _file(self, identifier):
        if uuid.UUID(identifier).hex != identifier:
            raise ValueError("invalid_identifier")
        return self.root / (identifier + ".json")

    def list(self):
        if self.root.is_symlink():
            raise OSError("linked_library")
        found = {}
        damaged = 0
        for path in self.root.glob("*.json"):
            try:
                if path.is_symlink():
                    raise ValueError("linked_profile")
                self._file(path.stem)
                found[path.stem] = PromptProfile.decode(path.read_bytes())
            except (ValueError, OSError):
                damaged += 1
        return dict(sorted(found.items(), key=lambda row: (row[1].name.casefold(), row[0]))), damaged

    def save(self, profile, *, identifier=None, expected=None):
        if not isinstance(profile, PromptProfile):
            raise ValueError("invalid_profile")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise ValueError("linked_library")
        if identifier is None:
            identifier = uuid.uuid4().hex
        else:
            file = self._file(identifier)
            if file.is_symlink() or PromptProfile.decode(file.read_bytes()) != expected:
                raise ValueError("profile_changed")
        file = self._file(identifier)
        fd, temporary = tempfile.mkstemp(prefix=".prompt-", dir=self.root)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(profile.encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, file)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return identifier

    def delete(self, identifier, *, expected):
        file = self._file(identifier)
        if file.is_symlink() or PromptProfile.decode(file.read_bytes()) != expected:
            raise ValueError("profile_changed")
        file.unlink()


def encode_part(kind, value, extension):
    if kind not in ("instruction", "task") or not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("invalid_part")
    if extension == "json":
        return json.dumps({"version": 1, kind: value}, ensure_ascii=False, indent=2).encode()
    if extension in ("txt", "md"):
        return value.encode()
    raise ValueError("invalid_format")


def decode_part(kind, raw, extension):
    value = raw.decode("utf-8-sig")
    if extension == "json":
        obj = json.loads(value)
        if (not isinstance(obj, dict) or type(obj.get("version")) is not int or obj["version"] != 1
                or set(obj) != {"version", kind}):
            raise ValueError("invalid_part")
        value = obj[kind]
    encode_part(kind, value, extension)
    return value


def instruction_default(key, value=None, *, clear=False):
    """One private default per workspace/language. Never include the task."""
    if key not in {prefix + lang for prefix in ("oc_wiki_prompt_", "oca_instruction_", "ocd_instruction_")
                   for lang in ("ru", "en")}:
        raise ValueError("invalid_scope")
    folder = library_path() / "defaults"
    path = folder / (key + ".json")
    if folder.parent.is_symlink() or folder.is_symlink() or path.is_symlink():
        raise OSError("linked_default")
    if clear:
        path.unlink(missing_ok=True)
        return
    if value is None:
        return decode_part("instruction", path.read_bytes(), "json") if path.exists() else None
    data = encode_part("instruction", value, "json")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
