from pydantic import BaseModel
from typing import Any, Optional

class BaseResponse(BaseModel):
    """统一响应体"""
    code: int = 200
    msg: str = "success"
    data: Optional[Any] = None
