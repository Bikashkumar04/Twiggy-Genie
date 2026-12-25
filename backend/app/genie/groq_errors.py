from groq import APIError, BadRequestError


def provider_error_body(error: APIError) -> dict:
    body = error.body if isinstance(error.body, dict) else {}
    details = body.get("error", body)
    return details if isinstance(details, dict) else {}


def is_tool_call_failure(error: APIError) -> bool:
    if not isinstance(error, BadRequestError):
        return False
    body = provider_error_body(error)
    return body.get("code") == "tool_use_failed" or "failed_generation" in body
