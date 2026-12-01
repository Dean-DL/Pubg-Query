from pydantic import BaseModel, Field

class TaskTriggerRequest(BaseModel):
    task_type: str = Field(default="all", max_length=32, description="任务类型，如 ban_7xi / rank_bn / all")
