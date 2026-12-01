from typing import Annotated, Literal, Optional
from pydantic import AfterValidator, BaseModel, Field, ConfigDict, field_validator, model_validator


def clean_management_status(value):
    if any(ord(char) < 32 for char in value):
        raise ValueError("账号状态不能包含控制字符")
    return value.strip()


ManagementStatus = Annotated[str, Field(max_length=48), AfterValidator(clean_management_status)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(StrictModel):
    username: str = Field(min_length=3, max_length=40)
    password: str = Field(min_length=6, max_length=128)


class PasswordChange(StrictModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class RecordInput(StrictModel):
    game_id: str = Field(default="", max_length=128)
    login_account: str = Field(default="", max_length=128)
    category: str = Field(default="未分类", max_length=48)
    source_status: str = Field(default="正常", max_length=30)
    rank: str = Field(default="", max_length=80)
    level: str = Field(default="", max_length=80)
    equipment: str = Field(default="", max_length=4000)
    asset_notes: str = Field(default="", max_length=4000)
    management_status: ManagementStatus = ""
    notes: str = Field(default="", max_length=4000)
    steam_id: str = Field(default="", max_length=128)
    phone: str = Field(default="", max_length=80)
    email: str = Field(default="", max_length=256)
    email_url: str = Field(default="", max_length=500)
    ban_start: Optional[str] = Field(default=None, max_length=50)
    ban_days: Optional[float] = Field(default=None, ge=1/1440, le=36500, allow_inf_nan=False)
    version: Optional[int] = Field(default=None, ge=1)

    @field_validator("game_id", "login_account", "category", "source_status", "steam_id", "phone", "email", "email_url", "rank", "level")
    @classmethod
    def trim_text(cls, value):
        value = value.strip()
        if any(ord(char) < 32 for char in value):
            raise ValueError("文字字段不能包含控制字符")
        return value

    @model_validator(mode="after")
    def identifier_required(self):
        if not (self.game_id or self.login_account):
            raise ValueError("游戏ID和登录账号至少填写一项")
        self.category = self.category or "未分类"
        return self


class BanInput(StrictModel):
    start_at: str = Field(min_length=1, max_length=50)
    days: float = Field(ge=1/1440, le=36500, allow_inf_nan=False)
    version: int = Field(ge=1)


class VersionInput(StrictModel):
    version: int = Field(ge=1)


class AccountMetadata(VersionInput):
    asset_notes: str = Field(max_length=4000)
    management_status: ManagementStatus


class AccountStatusInput(VersionInput):
    management_status: ManagementStatus


class StatusOption(StrictModel):
    original: ManagementStatus = ""
    label: ManagementStatus


class StatusOptionsInput(StrictModel):
    original: list[ManagementStatus] = Field(max_length=500)
    options: list[StatusOption] = Field(max_length=500)


class ManualStatusInput(VersionInput):
    source_status: Annotated[str, Field(max_length=30), AfterValidator(clean_management_status)] = ""
    ban_start: Optional[str] = Field(default=None, max_length=50)
    ban_days: Optional[float] = Field(default=None, ge=1/1440, le=36500, allow_inf_nan=False)


class ImportInput(StrictModel):
    filename: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=7_000_000)
    category: str = Field(default="", max_length=48)


class ImportConfirm(StrictModel):
    preview_id: str = Field(min_length=20, max_length=100)
    skip_invalid: bool = False


class RosterImport(StrictModel):
    category: Annotated[str, Field(min_length=1, max_length=48), AfterValidator(clean_management_status)]
    group: str = Field(default="", max_length=24)
    content: str = Field(default="", max_length=1_100_000)

    @model_validator(mode="after")
    def choose_one_source(self):
        if not self.category or bool(self.group) == bool(self.content):
            raise ValueError("请选择目标分组，并提供一项名单来源")
        return self


class ExportInput(StrictModel):
    owner_id: Optional[int] = Field(default=None, ge=1)
    category: str = Field(default="", max_length=48)
    status: str = Field(default="", max_length=20)
    q: str = Field(default="", max_length=128)
    official_status: str = Field(default="", max_length=20)
    management_status: ManagementStatus = ""


class SearchInput(StrictModel):
    page: int = Field(default=1, ge=1)
    owner_id: Optional[int] = Field(default=None, ge=1)
    category: str = Field(default="", max_length=48)
    status: str = Field(default="", max_length=20)
    q: str = Field(default="", max_length=128)
    trash: bool = False
    official_status: str = Field(default="", max_length=20)
    management_status: ManagementStatus = ""
    sort: Literal["status", "rank"] = "status"


class SyncInput(StrictModel):
    record_id: Optional[int] = Field(default=None, ge=1)
    category: str = Field(default="", max_length=48)

    @model_validator(mode="after")
    def one_scope_only(self):
        if self.record_id is not None and self.category:
            raise ValueError("请只选择单个账号或一个分组")
        return self
