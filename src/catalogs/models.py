from typing import Literal
from pydantic import BaseModel


class CatalogItem(BaseModel):
    name: str
    type: Literal["file", "directory"]
    path: str
    id: int | None = None
    size_bytes: int | None = None
