from .container import Platform
from ..layers.auth import AuthError, Principal

from fastapi import Request, Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

bearer = HTTPBearer()

def plat(request: Request) -> Platform:
    return request.app.state.platform

def principal(request: Request, creds: HTTPAuthorizationCredentials = Depends(bearer)) -> Principal:
    try:
        return plat(request).auth.verify(creds.credentials)
    except AuthError as e:
        raise HTTPException(401, str(e), headers={"WWW-Authenticate": "Bearer"})