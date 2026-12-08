from .container import Platform
from fastapi import Request, Depends


def plat(request: Request) -> Platform:
    return request.app.state.platform

