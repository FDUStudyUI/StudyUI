"""Scientific services. Importing the package never starts or loads a kernel."""

__all__ = ["FileWorkflowClient"]


def __getattr__(name):
    if name == "FileWorkflowClient":
        from .file_workflow_client import FileWorkflowClient

        return FileWorkflowClient
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
