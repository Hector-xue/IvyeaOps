"""浏览器与网页查询共用的授权状态。"""
from app.core.errors import ServiceError


class SessionReview(ServiceError):
    """供应商限制或身份未确认。暂停使用，保留密文等待本人处理。"""


class LoginExpired(SessionReview):
    """登录已失效，停止联网。与授权撤销、身份不符及风控复核分开处理。"""
