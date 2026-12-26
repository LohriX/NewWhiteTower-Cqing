"""认知层的安全错误类型：只携带稳定错误码与面向用户的短消息。"""

from __future__ import annotations


class CognitionError(Exception):
    code = "cognition_error"
    default_message = "认知服务暂时不可用，桌宠会继续在本地自主运行。"

    def __init__(self, user_message: str | None = None, *, code: str | None = None) -> None:
        if user_message is None:
            user_message = self.default_message
        super().__init__(user_message)
        self.user_message = user_message
        self.code = code or self.code


class NotConfiguredError(CognitionError):
    code = "not_configured"
    default_message = "尚未配置这个认知角色，桌宠会继续在本地自主运行。"


class MissingCredentialError(CognitionError):
    code = "missing_credential"
    default_message = "未找到模型 API Key；请设置配置中的环境变量，或使用本机安全存储中的已有凭据。"


class BudgetExceededError(CognitionError):
    code = "budget_exceeded"
    default_message = "今日模型预算已用完，先保持本地模式。"


class CircuitOpenError(CognitionError):
    code = "circuit_open"
    default_message = "模型服务连续失败，已暂时熔断；稍后会自动重试。"


class ProviderTimeoutError(CognitionError):
    code = "timeout"
    default_message = "模型响应超时，这次先不处理；本地活动不受影响。"


class ProviderUnavailableError(CognitionError):
    code = "provider_unavailable"
    default_message = "模型服务暂时不可用，这次先保持安静。"


class RateLimitError(CognitionError):
    code = "rate_limited"
    default_message = "模型服务当前限流，请稍后再试。"


class AuthenticationError(CognitionError):
    code = "authentication"
    default_message = "模型凭据无效，请检查配置；本地自主活动不受影响。"


class ProviderRequestError(CognitionError):
    code = "provider_request"
    default_message = "模型请求未被接受，请检查供应商、模型名与配置。"


class MalformedResponseError(CognitionError):
    code = "malformed_response"
    default_message = "模型返回了无法解析的内容，这次先不处理。"

