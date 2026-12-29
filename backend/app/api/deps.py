import uuid
from typing import TypeVar

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

T = TypeVar("T")


def get_or_404(session: Session, model: type[T], id_: uuid.UUID, label: str = "resource") -> T:
    obj = session.get(model, id_)
    if obj is None:
        raise HTTPException(404, f"{label} not found")
    return obj


def paginate(session: Session, query, page: int, size: int) -> tuple[list, int]:
    total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = session.scalars(query.offset((page - 1) * size).limit(size)).all()
    return list(rows), total
