# 作用：实现 models 层的 errors 功能。
# 编写日期：2026-11-07
# 作者：Aameow


class UserInputError(ValueError):
    """可直接展示给用户的参数错误。"""


class WikiChallengeError(RuntimeError):
    """Wiki 访问被浏览器验证页拦截。"""


class WikiAuthError(RuntimeError):
    """灰机 Wiki 账号登录失败。"""


class WikiGateError(RuntimeError):
    """灰机自有网关拒绝或限流（huiji-gate-* 错误码）。"""

    def __init__(self, code: str, info: str = ""):
        super().__init__(f"{code}: {info}" if info else code)
        self.code = code
        self.info = info
