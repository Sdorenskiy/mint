"""Immutable document inputs, exact prompt assembly and local revision decisions.

No agent dependency or persistence; attachments are copies, not Wiki imports.
"""
from dataclasses import dataclass
import json
from pathlib import PurePath

from .agent_artifact import ArtifactWorkspace, ArtifactResult
from .prompts import default_text, fill


@dataclass(frozen=True)
class DocumentInput:
    role: str
    name: str
    data: bytes

    def __post_init__(self):
        if self.role not in ("template", "basis", "current") or not self.name or not self.data:
            raise ValueError("invalid_input")
        if not isinstance(self.data, bytes) or self.extension not in ("docx", "pdf", "txt", "md"):
            raise ValueError("invalid_input")
        if self.role in ("template", "current") and self.extension != "docx":
            raise ValueError("invalid_input")

    @property
    def extension(self):
        return PurePath(self.name).suffix.lower().lstrip(".")


def make_workspace(documents, *, output):
    inputs = tuple((f"input-{i}.{doc.extension}", doc.data) for i, doc in enumerate(documents, 1))
    return ArtifactWorkspace("docx" if output else None, inputs=inputs)


def document_prompt(instruction, task, documents, workspace, *, lang, editing=False):
    """Two editable fields remain verbatim; only visible technical contracts follow."""
    prompt = instruction + "\n\n" + task if instruction else task
    if tuple(doc.data for doc in documents) != tuple(data for _, data in workspace.inputs):
        raise ValueError("workspace_mismatch")
    if documents:
        mapping = [{"role": doc.role, "name": doc.name,
                    "path": str(workspace.root / name)}
                   for doc, (name, _) in zip(documents, workspace.inputs)]
        prompt += "\n\n" + fill(default_text("opencode_document_inputs", lang),
                                 {"files": json.dumps(mapping, ensure_ascii=False)},
                                 name="opencode_document_inputs")
    if editing:
        prompt += "\n\n" + default_text("opencode_document_edit", lang)
    if workspace.kind is not None:
        prompt += "\n\n" + fill(default_text("opencode_artifact_delivery", lang),
                                 {"format": "Word (.docx)", "path": str(workspace.path)},
                                 name="opencode_artifact_delivery")
    else:
        prompt += "\n\n" + default_text("opencode_document_chat", lang)
    return prompt


class DocumentVersions:
    """Immutable captured revisions; explicit decisions never change their bytes."""
    def __init__(self):
        self.items = []
        self.decisions = []
        self.current = None
        self.pending = None

    def offer(self, artifact, *, base):
        if (self.pending is not None or base != self.current or not isinstance(artifact, ArtifactResult)
                or artifact.kind != "docx" or artifact.status != "ready" or not artifact.data):
            raise ValueError("invalid_revision")
        self.items.append(artifact)
        self.decisions.append("pending")
        self.pending = len(self.items) - 1
        if self.current is None:
            self.accept()
        return len(self.items) - 1

    def accept(self):
        if self.pending is None:
            raise ValueError("no_pending")
        self.current = self.pending
        self.decisions[self.current] = "accepted"
        self.pending = None

    def reject(self):
        if self.pending is None:
            raise ValueError("no_pending")
        self.decisions[self.pending] = "rejected"
        self.pending = None

    def restore(self, index):
        if self.pending is not None or index not in range(len(self.items)) or self.decisions[index] != "accepted":
            raise ValueError("invalid_revision")
        self.current = index

    def current_input(self):
        if self.current is None:
            return ()
        return (DocumentInput("current", f"revision-{self.current + 1}.docx", self.items[self.current].data),)
