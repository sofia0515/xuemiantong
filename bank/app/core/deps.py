"""通用依赖：当前登录用户。

当前为开发期占位实现，通过 `X-User-Id` 请求头识别用户；
接入正式鉴权时只需替换 `get_current_user` 内部实现，路由层无需改动。
"""

from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core import raise_error
from app.db import get_db
from app.db.tables import User


def get_current_user(
    db: Annotated[Session, Depends(get_db)],
    x_user_id: Annotated[int | None, Header(alias="X-User-Id")] = None,
) -> User:
    """按请求头取出当前用户，缺失或不存在时抛 401。"""
    if x_user_id is None:
        raise_error(code=401, message="未登录：缺少 X-User-Id 请求头")
    user = db.get(User, x_user_id)
    if user is None:
        raise_error(code=401, message="用户不存在")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
