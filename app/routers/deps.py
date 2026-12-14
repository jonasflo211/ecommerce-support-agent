from typing import Annotated

from fastapi import Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db

DB = Annotated[Session, Depends(get_db)]
Limite = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]
