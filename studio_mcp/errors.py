class StudioError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류(비밀값 미포함)."""


class SetupNeeded(StudioError):
    """사용자가 해야 할 설정이 남음. 메시지는 '설정 필요: ...' 로 시작."""

    def __init__(self, msg: str):
        super().__init__(f"설정 필요: {msg}")


class LimitExceeded(StudioError):
    pass


class ApiError(StudioError):
    pass
