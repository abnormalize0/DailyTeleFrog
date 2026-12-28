"""
Этот файл служит для регистрации всех API-методов на общем `shared.app`.
Импорт каждого подмодуля — единственный способ выполнить его `@app.route(...)`
(побочный эффект импорта); `__all__` явно объявляет реэкспорт подмодулей
для статического анализа (`ruff` / `mypy`).
"""

from . import articles
from . import articles_popular
from . import articles_new
from . import articles_personal
from . import articles_item
from . import articles_data
from . import articles_like
from . import articles_dislike
from . import articles_comments
from . import comments_item
from . import comments_data
from . import comments_like
from . import comments_dislike
from . import users
from . import users_me
from . import users_me_email
from . import users_me_password
from . import users_subscription
from . import users_blacklist
from . import tags_subscription
from . import tags_blacklist
from . import auth_login
from . import auth_refresh
from . import auth_logout
from . import auth_logout_all
from . import health
from . import openapi

__all__ = [
    "articles",
    "articles_comments",
    "articles_data",
    "articles_dislike",
    "articles_item",
    "articles_like",
    "articles_new",
    "articles_personal",
    "articles_popular",
    "auth_login",
    "auth_logout",
    "auth_logout_all",
    "auth_refresh",
    "comments_data",
    "comments_dislike",
    "comments_item",
    "comments_like",
    "health",
    "openapi",
    "tags_blacklist",
    "tags_subscription",
    "users",
    "users_blacklist",
    "users_me",
    "users_me_email",
    "users_me_password",
    "users_subscription",
]
