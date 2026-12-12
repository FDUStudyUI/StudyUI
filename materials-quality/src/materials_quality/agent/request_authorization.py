"""Request-scoped kernel authorization for scientific canvas operations."""

from contextvars import ContextVar

session_id = ContextVar("studyui_kernel_request_session", default=None)


class KernelAuthorization:
    """Adapter for scientific routers; it never stores permission decisions."""

    def __init__(self, service, session_projects=None):
        self.service = service
        self.session_projects = session_projects

    def check_project(self, project_id):
        current = session_id.get()
        context = self.service.context(current)
        if project_id and context["project_id"] != project_id:
            if self.session_projects is not None and self.session_projects(current, project_id):
                return project_id
            raise PermissionError("工作流不属于当前会话的项目。")
        return context["project_id"]

    def authorize(self, *, project_id, action, task_authorized=True):
        current = session_id.get()
        project_id = self.check_project(project_id)
        context = self.service.context(current)
        self.service.authorize(
            current, action, {"type": "workspace", "id": project_id, "path": context["cwd"]}
        )
        return {"allowed": True}
